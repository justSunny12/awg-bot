"""Договор переезда по ресурсу: готовность и состав номерами записей, планы действий тем же расчётом, что сами
действия, занятость рычага и подъёма — `busy`, отказы хоста и соседей — вложенными частями.

Цена ошибки: карточка профиля считает чужие устройства или шлюз устройством человека; подтверждение отмены называет
одно число, а ответ отмены — другое; администратор получает ссылку на запись, которой после завершения не будет;
подтверждение завершения грозит шлюзу или расходится с тем, что сделает завершение; экран подготовки обещает свободный
порт, а подготовка отказывает; второе нажатие посреди включения навсегда занимает ключ отказом, и повтор не
исполняется.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import api as migration_api
from awgbot.agent.serve import ACTORS, CLASSES
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.idem import MemoryIdem
from awgbot.proto.transport.inproc import InProc

from ._make import NEXT


def _moved(w, *devices) -> None:
    for d in devices:
        w.traffic.online(w.twin(d))
    w.counters()
    w.sched("migration").run_woken()


def _refused(fn, *a) -> ApiError:
    with pytest.raises(ApiError) as e:
        fn(*a)
    return e.value


def _counts(p) -> tuple[int, ...]:
    return (p.profiles_done, p.profiles_total, p.devices_done, p.devices_total, p.gateways_done, p.gateways_total,
            p.moved)


# ── готовность ───────────────────────────────────────────────────────────────

def test_the_progress_of_a_profile_counts_its_own_devices_and_its_gateways_apart(w):
    ann, bob = w.user(700, "Ann"), w.user(701, "Bob")
    a_phone, a_gw = w.dev(ann, "Phone"), w.dev(ann, "NAS")
    w.devices.gateway_put(a_gw, True)
    b_phone, _ = w.dev(bob, "Phone"), w.dev(bob, "Laptop")
    w.started()
    _moved(w, a_phone, a_gw, b_phone)
    assert _counts(w.migration.progress(ann)) == (1, 1, 1, 1, 1, 1, 1), "в готовность профиля попали чужие устройства"
    assert _counts(w.migration.progress(bob)) == (0, 1, 1, 2, 0, 0, 1)
    assert _counts(w.migration.progress()) == (1, 2, 2, 3, 1, 1, 2), "двойник шлюза посчитан переехавшим устройством"


def test_the_moved_count_takes_twins_of_people_outside_the_composition(w):
    """Молчавшее устройство двойника получает, но в состав не входит; подключилось на двойнике — переехало: отмена его
    назовёт, и подтверждение отмены обязано назвать его тоже."""
    p = w.user(700, "Ann")
    w.dev(p, "Phone")
    quiet = w.dev(p, "Tablet", live=False)
    w.started()
    _moved(w, quiet)
    got = w.migration.progress()
    assert (got.devices_done, got.devices_total, got.moved) == (0, 1, 1)
    with w.admin_as():
        assert w.migration.cancel() == got.moved


def test_an_empty_composition_still_counts_the_moved_as_the_cancel_does(w):
    """Ни одно устройство не выходило на связь при включении — состав пуст; молчавшее подключилось на двойнике:
    подтверждение отмены называет то же число, что её ответ."""
    p = w.user(700, "Ann")
    quiet = w.dev(p, "Phone", live=False)
    w.started()
    _moved(w, quiet)
    got = w.migration.progress()
    assert (got.devices_total, got.complete, got.moved) == (0, True, 1), "переехавший при пустом составе не посчитан"
    with w.admin_as():
        assert w.migration.cancel() == got.moved


def test_no_migration_is_zeros_without_reading_the_devices(w, monkeypatch):
    p = w.user(700, "Ann")
    w.dev(p)
    w.prepared()
    reads: list[str] = []
    for op in ("all", "of_profile", "get"):
        monkeypatch.setattr(w.devices, op, lambda *a, _op=op: reads.append(_op))
    assert _counts(w.migration.progress()) == (0,) * 7 and _counts(w.migration.progress(p)) == (0,) * 7
    assert w.migration.members() == [] and reads == []


# ── состав ───────────────────────────────────────────────────────────────────

def test_the_members_go_by_the_old_records_and_name_the_twin(w):
    p = w.user(700, "Ann")
    ids = [w.dev(p, f"D{i}", live=False) for i in range(10)]
    # два живых, чьё множество обходится не по возрастанию: порядок строк — порядок прежних записей, а не обхода
    x, y = next((a, b) for a in ids for b in ids if a < b and a % 8 != b % 8 and list({a, b}) != sorted({a, b}))
    w.traffic.online(x)
    w.traffic.online(y)
    w.started()
    _moved(w, y)
    got = w.migration.members()
    assert [(m.device, m.profile, m.gateway, m.moved) for m in got] == [(w.twin(x), p, False, False),
                                                                        (w.twin(y), p, False, True)]
    assert all(isinstance(m.seen, str) and m.seen for m in got), "выход на связь не моментом"


def test_the_members_of_a_profile_mark_the_gateway_and_lose_the_removed(w):
    ann, bob = w.user(700, "Ann"), w.user(701, "Bob")
    phone, gw = w.dev(ann, "Phone"), w.dev(ann, "NAS")
    w.devices.gateway_put(gw, True)
    b1, b2 = w.dev(bob, "Phone"), w.dev(bob, "Laptop")
    w.started()
    assert [(m.device, m.gateway) for m in w.migration.members(ann)] == [(w.twin(phone), False), (w.twin(gw), True)]
    w.devices.remove(b2)
    assert [m.device for m in w.migration.members(bob)] == [w.twin(b1)], "удалённое в окне осталось в составе"
    assert len(w.migration.members()) == 3


# ── планы ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("case", ["moved", "still", "gateway", "twinless"])
def test_the_finish_plan_is_what_the_finish_does(w, case):
    p = w.user(700, "Ann")
    keep, d = w.dev(p, "Phone"), w.dev(p, "X")
    if case == "gateway":
        w.devices.gateway_put(d, True)
    w.started()
    t_keep, t_d = w.twin(keep), w.twin(d)
    if case == "moved":
        _moved(w, d)
    if case == "twinless":
        with w.admin_as():
            assert w.devices.twin_drop(t_d)
    plan = w.migration.finish_plan()
    assert plan.dropped == [t_keep] + ([t_d] if case == "still" else []), "шлюз или переехавший — среди уронённых"
    assert plan.twinless == ([d] if case == "twinless" else [])
    with w.admin_as():
        got = w.migration.finish()
    assert got.failed == []
    if case == "twinless":               # двойник рождён завершением — он и есть запись, что перестанет работать
        assert got.dropped[:-1] == plan.dropped and got.dropped[-1] not in (keep, d, t_keep)
    else:
        assert got.dropped == plan.dropped


def test_the_start_plan_is_what_the_start_does(w):
    ann, bob = w.user(700, "Ann"), w.user(701, "Bob")
    w.dev(ann, "Phone")
    gw = w.dev(ann, "NAS")
    w.devices.gateway_put(gw, True)
    w.dev(bob, "Phone")
    w.dev(bob, "Tablet", live=False)
    w.prepared()
    plan = w.migration.start_plan()
    with w.admin_as():
        got = w.migration.start()
    assert (plan.profiles, plan.devices, plan.gateways, plan.create) == (got.profiles, got.devices, got.gateways,
                                                                         got.born) == (2, 2, 1, 4)


def test_the_prepare_plan_names_what_the_prepare_takes(w):
    plan = w.migration.prepare_plan()
    assert (plan.interface, plan.port, plan.port_free, plan.subnet_free) == (NEXT, None, True, True)
    assert plan.subnet_prefix
    named = w.migration.prepare_plan(51999, "203.0.113")
    assert (named.port, named.port_free, named.subnet_prefix, named.subnet_free) == (51999, True, "203.0.113", True)
    taken = w.migration.prepare_plan(None, "192.0.2")
    assert taken.subnet_free is False, "занятая подсеть названа свободной"
    assert w.migration.prepare_plan(None, "192.0.2").subnet_prefix == plan.subnet_prefix, \
        "занятая подсеть названа как та, что возьмёт подготовка"
    with w.admin_as():
        e = _refused(w.migration.prepare, None, "192.0.2")
    assert (e.name, e.data["why"]) == ("failed", "subnet"), "подготовка взяла негодную подсеть, которую план заменил"
    with w.admin_as():
        got = w.migration.prepare()
    assert (got.interface, got.subnet_prefix) == (plan.interface, plan.subnet_prefix)
    assert w.migration.prepare_plan().interface not in (None, got.interface), "занятое имя названо свободным"


def test_a_listened_port_is_busy_for_the_plan_and_refused_by_the_prepare(w):
    w.listeners.reset("port_busy").answer_with("port_busy", lambda port: object() if port == 52001 else None)
    assert w.migration.prepare_plan(52001).port_free is False, "чужой слушатель не спрошен"
    with w.admin_as():
        e = _refused(w.migration.prepare, 52001, None)
    assert (e.name, e.data["why"]) == ("failed", "port")


# ── отказы ───────────────────────────────────────────────────────────────────

def _disp(w) -> InProc:
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"bot"}), actor_rules=ACTORS, idem=MemoryIdem())
    disp.add("migration", migration_api.Api, w.migration, only=frozenset({"start"}))
    return InProc(disp, client="bot", part="bot", via="agent")


def test_a_second_start_under_the_lever_is_busy_and_the_same_key_runs_after(w):
    w.dev(w.user(700))
    w.prepared()
    wire = _disp(w)
    inner: list[object] = []

    def during(iface: str) -> str:
        try:
            inner.append(wire.call("migration.start", {}, actor="telegram:1", idem="bot-DUMMY.1"))
        except Exception as e:                            # noqa: BLE001 — исход вызова и есть предмет проверки
            inner.append((getattr(e, "name", type(e).__name__), getattr(e, "data", {}).get("why")))
        return "198.51.100.1"
    w.resolver.reset("moving_start").answer_with("moving_start", during)
    with w.admin_as():
        w.migration.start()
    assert inner == [("busy", "starting")], "второе включение посреди первого не занятость рычага"
    w.resolver.reset("moving_start").answer("moving_start", "198.51.100.1")
    again, _fds = wire.call("migration.start", {}, actor="telegram:1", idem="bot-DUMMY.1")
    assert again["started"] is True and again["already"] == 1, "повтор тем же ключом не исполнился"


def test_a_resolver_refusal_on_start_is_nested(w):
    w.dev(w.user(700))
    w.prepared()
    w.resolver.reset("moving_start").raises(
        "moving_start", HostRefused(HostRefusal(op="unit.start", code="failed", why="exit", detail="DUMMY")))
    with w.admin_as():
        e = _refused(w.migration.start)
    assert (e.data["why"], e.data["host"]) == ("resolver", {"op": "unit.start", "code": "failed", "why": "exit",
                                                            "detail": "DUMMY"})
    w.resolver.reset("moving_start").raises("moving_start", ApiError("failed", {"why": "bind", "detail": "DUMMY"}))
    with w.admin_as():
        e = _refused(w.migration.start)
    assert (e.data["why"], e.data["refused"]) == ("resolver", {"name": "failed", "why": "bind", "detail": "DUMMY"})
