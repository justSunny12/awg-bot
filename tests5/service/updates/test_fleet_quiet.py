"""Такт набора без дела не идёт: ожидание шлюза вне хода держит такт, только пока его сессия открыта; закрытие сессии
шлюза с командой в пути будит такт (следующий в очереди получает команду); после неудавшегося отката такт шлюзам не
нужен. Решение из потока слушателя канала говорится сразу. Вернувшийся шлюз хода дополняет слово хода; старт хода —
поход на GitHub в счёт отметки проверки; поля и действия без дела убраны из договора.

Цена ошибки: шлюз, который не вернётся, навсегда держит такт — чтение службы хоста и опрос каналов слотов раз в 30 с;
второй шлюз ждёт возвращения первого; уведомление о догоне теряется перезапуском до такта; сообщение хода стоит со
старым «шлюз пропал», пока не случится другой повод; кнопка хода ходит на GitHub мимо правила «не чаще интервала».
"""
from __future__ import annotations

import itertools
from datetime import timedelta

import pytest

from awgbot.agent.updates import events as updates_events
from awgbot.agent.updates import model as updates_model
from awgbot.agent.updates._fleet import order, outside, plan
from awgbot.agent.updates.store import CHECKED, RUN, Store
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, moment, rider, upd_ack

JOB = "updates.fleet"


def _reads(u) -> int:
    return len(u.p.host.calls_of("update.state"))


def _channels(u) -> int:
    return len(u.p.fleet.slots.calls_of("channel"))


def _quiet(u, ticks: int = 4) -> tuple[int, int]:
    """Чтений службы хоста и каналов слотов за `ticks` тактов после первого (первый после старта ведёт набор
    целиком)."""
    u.st.tick(JOB)
    reads, chans = _reads(u), _channels(u)
    for _ in range(ticks):
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    return _reads(u) - reads, _channels(u) - chans


def _stand(make, record: dict, *, online: bool = False):
    u = make(Gw(1, online=online))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.check()                                        # список выпусков: шлюз на сборке из выпуска — участник
    Store(u.st.kernel).gw_put(1, {"run": "old", "id": "c1", "target": "v" + NEWER, "at": moment(), **record})
    return u


@pytest.mark.parametrize("hold", [False, True])
def test_a_lost_gateway_does_not_hold_the_tick_until_its_session_opens(make, hold):
    u = _stand(make, {"state": "lost", "lost_from": "accepted", "hold": hold})
    assert _quiet(u) == (0, 0), "пропавший шлюз держит такт: служба хоста или каналы читаются каждый такт"
    u.p.fleet.gws[1].online = True
    rider(u.st).opened(1, VERSION)
    before = _reads(u)
    u.st.tick(JOB)
    assert _reads(u) > before, "открытие сессии не разбудило такт"


def test_a_hold_of_an_offline_gateway_waits_for_its_session(make):
    u = _stand(make, {"state": "done", "hold": True})
    assert _quiet(u) == (0, 0), "удержание у шлюза без сессии держит такт"
    assert u.p.fleet.words("upd_commit") == []
    u.p.fleet.gws[1].online = True
    rider(u.st).opened(1, NEWER)
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd_commit")] == [1], "фиксация удержания не ушла открывшейся сессии"


@pytest.mark.parametrize("record", [
    {"run": "", "state": "sent", "why": "catchup"},
    {"state": "reverting", "hold": True, "pending": "upd_revert"},
    {"run": "", "state": "failed", "why": "catchup", "next_at": moment(), "final": False},
], ids=["command-in-flight", "reverting", "retry-due"])
def test_a_wait_of_a_gateway_without_session_does_not_hold_the_tick(make, record):
    u = _stand(make, record)
    assert _quiet(u)[0] == 0, "ожидание шлюза без сессии держит такт"


def test_after_a_failed_rollback_a_hold_in_session_does_not_hold_the_tick(make):
    u = _stand(make, {"run": "r1", "state": "done", "hold": True}, online=True)
    Store(u.st.kernel).put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "state": "rollback_failed", "steps": [],
                                      "undo": 0, "revert_failed": [1]})
    assert _quiet(u)[0] == 0, "после неудавшегося отката удержание шлюза держит такт"


def test_closing_the_session_of_a_gateway_with_a_command_lets_the_next_one_go(make):
    u = make(Gw(1, version=OLDER), Gw(2, version=OLDER))
    u.p.gh.add(OLDER)
    u.p.gh.add(VERSION)
    u.api.check()
    u.st.tick(JOB)
    u.st.tick(JOB)
    assert u.p.fleet.order() == [1], "команды вне хода — не по одному"
    u.p.fleet.gws[1].online = False
    rider(u.st).closed(1)
    u.st.tick(JOB)
    assert u.p.fleet.order() == [1, 2], "второй шлюз ждёт возвращения первого"


def test_closing_a_session_without_a_command_in_flight_does_not_wake_the_tick(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.api.check()
    u.st.tick(JOB)
    Store(u.st.kernel).gw_put(1, {"id": "c1", "run": "", "target": "v" + VERSION, "state": "done", "at": moment()})
    u.p.fleet.gws[1].online = False
    rider(u.st).closed(1)
    before = _reads(u)
    u.st.tick(JOB)
    assert _reads(u) == before, "закрытие сессии без команды в пути разбудило такт"


def test_a_catchup_done_is_told_before_the_tick(make):
    u = make(Gw(1))
    Store(u.st.kernel).gw_put(1, {"id": "c1", "run": "", "why": "catchup", "target": "v" + VERSION,
                                  "prev": "v" + OLDER, "state": "sent", "at": moment()})
    upd_ack(u.st, 1, {"id": "c1", "target": "v" + VERSION}, "done")
    assert len(u.st.events.of("evt_gateway_caught_up")) == 1, "о догоне не сказано до такта"


def test_a_quiet_tick_reads_the_run_at_most_twice(make, monkeypatch):
    u = make(Gw(1, online=False))
    u.st.tick(JOB)
    seen: list[str] = []
    real = Store.get_dict

    def spy(self, key):
        if key == RUN:
            seen.append(key)
        return real(self, key)
    monkeypatch.setattr(Store, "get_dict", spy)
    u.st.tick(JOB)
    assert len(seen) <= 2, f"такт без хода читает ход {len(seen)} раз"


_STATES = ("", "sent", "done", "lost", "reverting", "failed")
_FLAGS = ((False, False), (True, False), (False, True), (True, True))         # удержание, несданное слово
_NEXT = ("", "past", "future")
_RUNS = (None, "done", "rolled_back", "rollback_failed")
_AGES = ("fresh", "new_session", "old_session")         # команда свежая; срок вышел, сессия новая; сессия давняя


def test_when_the_tick_is_not_needed_it_does_nothing_to_a_gateway(make):
    """Вне хода такт без надобности шлюзу не шлёт слов, не говорит и не меняет его запись. Шлюз на версии выпуска
    набора: новые команды вне хода начинает приветствие (оно будит такт всегда)."""
    u = make(Gw(1))
    u.p.gh.add(OLDER)
    u.p.gh.add(VERSION)
    u.api.check()
    u.st.tick(JOB)
    c = u.api._c
    store = Store(u.st.kernel)
    cases = 0
    for state, (hold, pending), nxt, mine, run_state, online, age in itertools.product(
            _STATES, _FLAGS, _NEXT, (False, True), _RUNS, (False, True), _AGES):
        u.p.fleet.gws[1].online = online
        u.p.fleet.gws[1].since = T0 - timedelta(hours=1) if age == "old_session" else T0
        store.put_dict(RUN, {} if run_state is None else
                       {"id": "r1", "tag": "v" + VERSION, "state": run_state, "steps": [], "undo": 0,
                        "revert_failed": []})
        at = {"": "", "past": moment(T0 - timedelta(minutes=1)), "future": moment(T0 + timedelta(hours=1))}[nxt]
        rec = {"id": "c1", "run": "r1" if mine else "", "target": "v" + VERSION, "prev": "v" + OLDER,
               "state": state, "why": "catchup", "hold": hold,
               "at": moment() if age == "fresh" else moment(T0 - timedelta(minutes=45)),
               "pending": ("upd_revert" if state == "reverting" else "upd_commit") if pending else "",
               "next_at": at, "final": False, "tries": 1 if nxt else 0}
        store.gw_put(1, rec)
        if outside.needs_tick(c):
            continue
        cases += 1
        before = store.gw(1)
        out = order.tick(c, False, None, plan.once(c))
        case = (state, hold, pending, nxt, mine, run_state, online, age)
        assert not out.send and not out.emits and not out.server, f"такт без надобности действует: {case}"
        assert store.gw(1) == before, f"такт без надобности меняет запись шлюза: {case}"
    assert cases > 300


def test_a_lost_gateway_of_the_run_coming_back_updates_the_run_word(make):
    u = make(Gw(1), Gw(2))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    (s1, _), = u.p.fleet.words("upd")
    store = Store(u.st.kernel)
    st = store.gw(s1)
    st["lost_from"], st["state"] = st["state"], "lost"
    store.gw_put(s1, st)
    u.st.tick(JOB)
    before = len(u.st.events.of("evt_softwareUpdate_fleet_progress"))
    rider(u.st).opened(s1, VERSION)
    u.st.tick(JOB)
    said = u.st.events.of("evt_softwareUpdate_fleet_progress")[before:]
    assert [e.variant for e in said] == ["step"], "вернувшийся шлюз хода не дополнил слово хода"


def test_starting_a_run_notes_the_check(make):
    u = make()
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.st.clock.shift(hours=5)
    assert u.api.fleet_start("v" + NEWER)
    at = Store(u.st.kernel).get_dict(CHECKED).get("at")
    assert at == int(u.st.clock.now().timestamp()), "поход на GitHub при старте хода не отмечен"


def test_no_device_field_and_no_empty_after_delivery_action():
    assert "device" not in updates_model.FleetGw.__dataclass_fields__
    assert "updates.result_shown" not in updates_events.ACKS
