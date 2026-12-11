"""Прежний основной после завершения: не окно (двойники на нём не рождаются), гасится после перезапуска, записи,
оставшиеся на нём, уходят с ним; отмена — одной транзакцией без резолвера; планы — без службы хоста за окном.

Цена ошибки: второй переезд рождает двойников на уходящем интерфейсе; мёртвые записи карантина навсегда;
отмена роняет DNS двойников, с которыми живут люди.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.resolver.api import _ALL as RESOLVER_OPS
from awgbot.proto.errors import ApiError

from ._make import MAIN, NEXT
from .test_finish import _admin, _moving


def _resolver_calls(w) -> int:
    return sum(len(w.resolver.calls_of(op)) for op in RESOLVER_OPS)


def _quarantined(w) -> int:
    key = base64.b64encode(b"\xab" * 32).decode()
    got = w.devices.quarantine(key, key, "192.0.2.77", MAIN)
    assert got is not None
    return int(got)


def _refuse_retire(w) -> None:
    w.peers.api.reset("iface_retire").refuse("iface_retire", "unavailable", {"via": "core", "code": "busy",
                                                                             "why": "job"})


def _start_refused_without_twins(w) -> None:
    n = len(w.devices.all())
    with pytest.raises(ApiError):
        _admin(w, w.migration.start)
    assert len(w.devices.all()) == n, "включение после завершения родило двойников"


def test_after_the_finish_there_is_no_window_and_start_refuses_before_the_restart(w):
    _moving(w)
    _admin(w, w.migration.finish)
    assert w.migration.state().window is None, "прежний основной числится окном переезда"
    _start_refused_without_twins(w)


def test_after_the_restart_with_a_refused_retire_start_still_refuses(w):
    _moving(w)
    _admin(w, w.migration.finish)
    _refuse_retire(w)
    w.rebuild()
    w.start("migration")
    assert MAIN in w.peers.old and w.migration.state().window is None
    _start_refused_without_twins(w)


def test_a_record_left_on_the_former_main_goes_with_it_after_the_retire(w):
    _moving(w)
    q = _quarantined(w)
    assert w.migration.finish_plan().stay == [q], "план завершения не назвал запись, которая уйдёт с прежним"
    before = w.devices.unassigned_count()
    _admin(w, w.migration.finish)
    _refuse_retire(w)
    w.rebuild()
    w.start("migration")
    assert q in {int(d.id) for d in w.devices.all()}, "запись снята до удачного гашения"
    w.peers.api.reset("iface_retire").answer_with("iface_retire", w.peers._retire)
    w.tick("migration.watch")
    assert q not in {int(d.id) for d in w.devices.all()}, "запись прежнего интерфейса пережила его гашение"
    assert w.devices.unassigned_count() == before - 1


def test_cancel_outside_a_migration_is_not_running(w):
    with pytest.raises(ApiError) as e:
        _admin(w, w.migration.cancel)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "not_running")


def test_cancel_does_not_call_the_resolver(w):
    _moving(w)
    n = _resolver_calls(w)
    _admin(w, w.migration.cancel)
    assert _resolver_calls(w) == n, "отмена позвала резолвер"
    assert w.migration.state().stage == "prepared"


def test_the_plans_take_the_window_by_name_from_the_peers_table(w):
    """Окно — по имени из таблицы `peers`: сам переезд интерфейсы у службы хоста для планов не читает (связь
    плана завершения читает модуль трафика, не переезд)."""
    _moving(w)
    n = len(w.peers.api.calls_of("ifaces"))
    w.migration.start_plan()
    w.migration.finish_plan()
    assert len(w.peers.api.calls_of("ifaces")) == n, "план читает интерфейсы у службы хоста"


def _retired_with_forget_failing_once(w, monkeypatch):
    real = w.devices.forget
    failed: list[int] = []

    def forget(device):
        if not failed:
            failed.append(int(device))
            raise RuntimeError("DUMMY")
        return real(device)
    monkeypatch.setattr(w.devices, "forget", forget)
    return failed


def test_a_refused_forget_keeps_the_row_and_the_next_tick_finishes_without_a_second_retire(w, monkeypatch):
    _moving(w)
    q = _quarantined(w)
    _admin(w, w.migration.finish)
    failed = _retired_with_forget_failing_once(w, monkeypatch)
    w.rebuild()
    w.start("migration")
    assert failed == [q] and MAIN in w.peers.old, "строка прежнего снята, хотя записи на нём остались"
    assert q in {int(d.id) for d in w.devices.all()}
    w.tick("migration.watch")
    assert q not in {int(d.id) for d in w.devices.all()} and w.peers.old == []


def test_a_refused_retire_does_not_repeat_the_resolver_once_its_address_is_off(w):
    """Адрес резолвера снимается до гашения; снятый этим процессом не снимается заново, пока повтор ждёт гашения;
    строка и записи стоят, пока прежний не погашен."""
    _moving(w)
    _admin(w, w.migration.finish)
    _refuse_retire(w)
    w.rebuild()
    w.start("migration")
    w.tick("migration.watch")
    w.tick("migration.watch")
    assert w.resolver.calls_of("moving_promote") == [{"old": MAIN}] * 2, \
        "финал и старт — и только: резолвер повторяется, пока гашение отказывает"
    assert len(w.peers.api.calls_of("iface_retire")) == 3 and MAIN in w.peers.old


def test_a_refusal_in_the_middle_of_cancel_leaves_nothing(w, monkeypatch):
    _moving(w)
    real = w.identity.code_retarget
    seen: list[int] = []

    def flaky(*a, **kw):
        seen.append(1)
        if len(seen) == 2:
            raise RuntimeError("DUMMY")
        return real(*a, **kw)
    monkeypatch.setattr(w.identity, "code_retarget", flaky)
    total = w.migration.progress().devices_total
    with pytest.raises(RuntimeError):
        _admin(w, w.migration.cancel)
    assert w.migration.state().stage == "running", "отмена оставила полувыключенный переезд"
    assert w.migration.progress().devices_total == total, "отмена посреди сняла состав"


def test_a_device_born_in_the_window_past_the_plan_stays_one_record_on_main(w, monkeypatch):
    """Пара родилась, пока закрывались прежние: первое завершение её не закрыло и не повышает (сверка по базе в
    транзакции повышения), второе закрывает — на новом основном одна запись."""
    p, _ = _moving(w)
    from awgbot.agent.migration import _exits
    real = _exits._close
    born: list[int] = []

    def close(c, old, twin, keys):
        if not born:
            born.append(int(w.dev(p, "Late")))
        return real(c, old, twin, keys)
    monkeypatch.setattr(_exits, "_close", close)
    first = _admin(w, w.migration.finish)
    assert first.promoted is None and first.failed == [born[0]], first
    assert w.migration.state().stage == "running", "повышение при паре, родившейся после плана"
    assert w.peers.api.calls_of("iface_promote") == []
    monkeypatch.setattr(_exits, "_close", real)
    second = _admin(w, w.migration.finish)
    assert second.promoted == NEXT and second.failed == [], second
    w.rebuild()
    w.start("migration")
    late = [d for d in w.devices.all() if d.name == "Late"]
    assert [(d.iface, d.twin_of) for d in late] == [(NEXT, None)], late


def test_a_device_born_on_main_past_the_plan_without_a_twin_holds_the_promotion(w, monkeypatch):
    """Устройство родилось на основном, пока закрывались пары, а его двойник не встал: первое завершение не
    повышает и называет запись, второе рождает двойника и повышает."""
    p, _ = _moving(w)
    from awgbot.agent.kernel.host import HostRefused
    from awgbot.agent.migration import _exits, _start
    from awgbot.proto.errors import HostRefusal
    real = _exits._close
    born: list[int] = []

    def refused(*a, **kw):
        raise HostRefused(HostRefusal(op="peer.put", code="unavailable"))

    def close(c, old, twin, keys):
        if not born:
            with monkeypatch.context() as m:
                m.setattr(_start, "birth", refused)
                born.append(int(w.dev(p, "Late")))
        return real(c, old, twin, keys)
    monkeypatch.setattr(_exits, "_close", close)
    first = _admin(w, w.migration.finish)
    assert first.promoted is None and first.failed == [born[0]], first
    late = [d for d in w.devices.all() if d.name == "Late"]
    assert [(int(d.id), d.iface, d.twin_of) for d in late] == [(born[0], MAIN, None)], late
    monkeypatch.setattr(_exits, "_close", real)
    second = _admin(w, w.migration.finish)
    assert second.promoted == NEXT and second.failed == [], second


def test_a_retire_that_put_the_interface_down_but_failed_on_autostart_is_repeated(w):
    """Первое гашение опустило интерфейс, а снятие с автозагрузки отказало: следующий такт гасит снова (иначе
    после перезагрузки он поднимется со старыми пирами); записи и строка — только после удачного."""
    _moving(w)
    q = _quarantined(w)
    _admin(w, w.migration.finish)
    tries: list[str] = []

    def retire(iface):
        tries.append(iface)
        if len(tries) == 1:
            w.peers.retired.append(iface)                  # опущен: в ядре его больше нет
            raise ApiError("unavailable", {"via": "core", "code": "failed", "why": "disable"})
        return w.peers._retire(iface)
    w.peers.api.reset("iface_retire").answer_with("iface_retire", retire)
    w.rebuild()
    w.start("migration")
    assert MAIN in w.peers.old and q in {int(d.id) for d in w.devices.all()}, "записи сняты до удачного гашения"
    w.tick("migration.watch")
    assert tries == [MAIN, MAIN], "гашение не повторено после отказа снятия с автозагрузки"
    assert w.peers.old == [] and q not in {int(d.id) for d in w.devices.all()}
