"""
После восстановления — ожидание факта: шлюз вышел на связь (hello слота) —
одно событие без звука; не вышел за 15 минут — одно событие на слот,
свой вариант для пустого и непустого сервера, дальше ожидание снято. Снятый
после бэкапа слот не ждём. Ожидание читается и пишется под одним замком:
hello двух слотов и hello против такта из разных потоков. События — в очереди
(настоящей, строгой): имя, вариант, срочность и поля шлюза.

Цена ошибки: два hello разом (потоки приёма) затирали друг другу снятое — через
15 минут админ получал «не вышел на связь» о шлюзе, который вышел; hello посреди
такта — «на связи» и «не вышел» об одном шлюзе одновременно.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.util import timeutil
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.integration

REPORT = {"empty": False, "slots": [
    {"slot": 1, "case": "same", "name": "NASPi", "label": "", "link_if": "awglink"},
    {"slot": 2, "case": "rekeyed", "name": "Pi4", "label": "дача", "link_if": "awglink2"},
    {"slot": 3, "case": "removed", "name": "Pi3", "label": "", "link_if": "awglink3"}]}


def _late(services, minutes: int) -> None:
    import json
    w = json.loads(services.db.get_state("restore_wait"))
    w["at"] = timeutil.to_iso(timeutil.shift(timeutil.now(), -minutes * 60))
    services.db.set_state("restore_wait", json.dumps(w))


def _step(services, call) -> list:
    """Что выпустил именно этот шаг: ответ шага пуст, события — из очереди."""
    assert call() == [], "место выпуска вернуло уведомления вместо событий"
    return eventkit.take(services)


def _slot(e) -> int:
    return int(e.fields["slot"]["id"])


def test_hello_after_a_restore_is_reported_once_without_sound(services):
    services.restore_wait_start(REPORT)
    [back] = _step(services, lambda: services.restore_wait_hello(2))
    assert (back.name, back.role, back.urgency) == (ev.evt_backup_gateway_back, "admin", "silent")
    # слота в базе нет (снят после копии) — имя и подпись из отчёта, без ссылки на карточку
    assert back.fields == {"slot": {"id": 2, "name": "Pi4"}, "label": "дача", "removed": True}, back.fields
    assert _step(services, lambda: services.restore_wait_hello(2)) == [], "второе «на связи»"
    assert _step(services, lambda: services.restore_wait_hello(3)) == [], \
        "снятый после создания резервной копии слот ждали"


def test_after_fifteen_minutes_one_notice_per_silent_slot(services):
    services.restore_wait_start(REPORT)
    _step(services, lambda: services.restore_wait_hello(1))
    _late(services, 14)
    assert _step(services, services.restore_wait_tick) == [], "срок ещё не вышел"
    _late(services, 16)
    [late] = _step(services, services.restore_wait_tick)
    assert (late.name, late.urgency) == (ev.name(ev.evt_backup_gateway_not_back, "same_link"), "silent"), late
    assert late.fields == {"slot": {"id": 2, "name": "Pi4"}, "label": "дача", "removed": True,
                           "iface": "awglink2", "no_bot": False}, late.fields
    assert _step(services, services.restore_wait_tick) == []
    assert _step(services, lambda: services.restore_wait_hello(2)) == [], "ожидание не снято"


def test_on_an_empty_server_the_notice_names_the_reconnect_path(services):
    """Пустой сервер: ключи линка на шлюзе могут быть новее бэкапа — путь
    один, «🔁 Настроить заново», без файлов и команд (вариант события)."""
    services.restore_wait_start({**REPORT, "empty": True})
    _late(services, 16)
    late = _step(services, services.restore_wait_tick)
    assert [e.name for e in late] == [ev.name(ev.evt_backup_gateway_not_back, "empty_server")] * 2, late
    assert [_slot(e) for e in late] == [1, 2] and late[1].fields["label"] == "дача"
    assert all("no_bot" not in e.fields for e in late), "строки без бота у пустого сервера нет"


def test_a_gateway_already_on_link_before_the_report_is_not_waited_for(services):
    """Слушатель канала поднимает такт живости планировщика, и шлюз может сказать
    hello раньше отчёта о восстановлении: его сессия в этом процессе уже открыта
    (запись hello; на старте её снимает gwlink_sessions_reset) — ожидание на него
    не ставится, «на связи» уходит сразу, а через срок «не вышел» о нём не будет."""
    services.gwlink_session_opened(2, "3.5.0", 2, caps=["cfg1"])
    [back] = _step(services, lambda: services.restore_wait_start(REPORT))
    assert (back.name, back.urgency, _slot(back)) == (ev.evt_backup_gateway_back, "silent", 2), back
    assert _step(services, lambda: services.restore_wait_hello(2)) == [], "подключённый до отчёта слот всё же ждали"
    _late(services, 16)
    late = _step(services, services.restore_wait_tick)
    assert [_slot(e) for e in late] == [1] and late[0].fields["slot"]["name"] == "NASPi", late


def test_a_slot_with_a_session_from_the_previous_process_is_still_waited_for(services, make_active_client):
    """Запись сессии прежнего процесса — не факт: старт её снимает (gwlink_sessions_reset),
    и слот ждёт hello как обычно. Слот заведён — имя и подпись по его строке, со ссылкой."""
    admin = make_active_client(name="Админ", tg_id=1, device_limit=0)
    pi = services.add_device(admin.id, "Pi4")
    services.db.gateway_add(pi.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    services.gwlink_session_opened(2, "3.5.0", 2, caps=["cfg1"])
    services.gwlink_sessions_reset()
    assert _step(services, lambda: services.restore_wait_start(REPORT)) == []
    [back] = _step(services, lambda: services.restore_wait_hello(2))
    gw = services.db.gateway(2)
    assert back.fields == {"slot": {"id": 2, "name": services._gw_name(gw)}, "label": gw.label or "",
                           "removed": False}, back.fields


def _interleave(services, monkeypatch, first, second):
    """first читает ожидание и замирает; second идёт целиком; first дописывает.
    С замком second ждёт first. Возвращает (итог first, итог second)."""
    paused, go = threading.Event(), threading.Event()
    real = services._wait
    out = {}

    def slow():
        w = real()
        if threading.current_thread().name == "first" and not paused.is_set():
            paused.set()
            go.wait(5)
        return w
    monkeypatch.setattr(services, "_wait", slow)
    a = threading.Thread(target=lambda: out.__setitem__("first", first()), name="first")
    a.start()
    assert paused.wait(5)
    b = threading.Thread(target=lambda: out.__setitem__("second", second()), name="second")
    b.start()
    b.join(0.5)
    go.set()
    a.join(10)
    b.join(10)
    return out["first"], out["second"]


def test_two_hellos_at_once_both_leave_the_wait(services, monkeypatch):
    services.restore_wait_start(REPORT)
    eventkit.take(services)
    assert _interleave(services, monkeypatch,
                       lambda: services.restore_wait_hello(1), lambda: services.restore_wait_hello(2)) == ([], [])
    back = eventkit.take(services)
    assert sorted((e.kind, _slot(e)) for e in back) == [(ev.evt_backup_gateway_back, 1),
                                                         (ev.evt_backup_gateway_back, 2)], back
    assert not services.db.get_state("restore_wait"), \
        f"hello одного слота затёрло снятие другого: {services.db.get_state('restore_wait')}"
    assert _step(services, services.restore_wait_tick) == []


def test_a_hello_during_the_tick_is_not_reported_as_both_back_and_not_back(services, monkeypatch):
    services.restore_wait_start(REPORT)
    eventkit.take(services)
    _late(services, 16)
    _interleave(services, monkeypatch, lambda: services.restore_wait_tick(), lambda: services.restore_wait_hello(1))
    said = {e.kind for e in eventkit.take(services) if _slot(e) == 1}
    assert said and len(said) == 1, f"о «NASPi» сказано и «на связи», и «не вышел»: {said}"
    assert not services.db.get_state("restore_wait")


def test_nothing_to_wait_for_when_no_slot_got_the_copy(services):
    services.restore_wait_start({"slots": [{"slot": 3, "case": "removed", "name": "Pi3"}]})
    assert not services.db.get_state("restore_wait") and _step(services, services.restore_wait_tick) == []


def test_a_gateway_without_a_bot_is_sent_to_the_command_on_it_not_to_a_chat(services, monkeypatch):
    """У шлюза нет своего бота: «загляни в чат бота шлюза» вело бы в чат, которого нет, —
    строка называет команду здоровья на самом шлюзе (поле `no_bot` события). Шлюз с ботом —
    прежняя строка."""
    from awgbot.domain.notices import backup as nb
    services.restore_wait_start(REPORT)
    services.restore_wait_hello(1)
    eventkit.take(services)
    _late(services, 16)
    assert services._wait_no_bot(99) is False, "слота нет — строка как у шлюза с ботом"
    monkeypatch.setattr(services, "_wait_no_bot", lambda slot: slot == 2)
    [late] = _step(services, services.restore_wait_tick)
    with_bot = nb.gateway_not_back("DUMMY", empty=False, bot={})
    without = nb.gateway_not_back("DUMMY", empty=False, bot={}, no_bot=True)
    assert with_bot != without and "awg-bot call gw.health" in without and "t.me/" not in without
    assert late.variant == "same_link" and late.fields["no_bot"] is True, late
    assert nb.gateway_not_back("DUMMY", empty=True, bot={}, no_bot=True) == nb.gateway_not_back("DUMMY", empty=True)
