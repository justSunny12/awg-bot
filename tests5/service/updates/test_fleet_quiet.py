"""Набор без срока такт не держит: пропавший шлюз и удержание у шлюза без сессии ждут открытия сессии, а не опрашивают
службу хоста каждые 30 с. Вернувшийся шлюз хода дополняет слово хода; старт хода — поход на GitHub в счёт
отметки проверки; поля и действия без дела убраны из договора.

Цена ошибки: шлюз, который не вернётся, навсегда держит такт — чтение службы хоста и разбор выпусков раз в 30 с;
сообщение хода стоит со старым «шлюз пропал», пока не случится другой повод; кнопка хода ходит на GitHub мимо
правила «не чаще интервала».
"""
from __future__ import annotations

from awgbot.agent.updates import events as updates_events
from awgbot.agent.updates import model as updates_model
from awgbot.agent.updates.store import CHECKED, Store

from ._make import NEWER, VERSION, Gw, moment, rider

JOB = "updates.fleet"


def _reads(u) -> int:
    return len(u.p.host.calls_of("update.state"))


def _quiet(u, ticks: int = 4) -> int:
    u.st.tick(JOB)                                       # первый такт после старта ведёт набор целиком
    before = _reads(u)
    for _ in range(ticks):
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    return _reads(u) - before


def _stand(make, record: dict):
    u = make(Gw(1, online=False))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.check()                                        # список выпусков: шлюз на сборке из выпуска — участник
    Store(u.st.kernel).gw_put(1, {"run": "old", "id": "c1", "target": "v" + NEWER, "at": moment(), **record})
    return u


def test_a_lost_gateway_does_not_hold_the_tick_until_its_session_opens(make):
    u = _stand(make, {"state": "lost", "lost_from": "accepted"})
    assert _quiet(u) == 0, "пропавший шлюз держит такт: служба хоста читается каждый такт"
    u.p.fleet.gws[1].online = True
    rider(u.st).opened(1, VERSION)
    before = _reads(u)
    u.st.tick(JOB)
    assert _reads(u) > before, "открытие сессии не разбудило такт"


def test_a_hold_of_an_offline_gateway_waits_for_its_session(make):
    u = _stand(make, {"state": "done", "hold": True})
    assert _quiet(u) == 0, "удержание у шлюза без сессии держит такт"
    assert u.p.fleet.words("upd_commit") == []
    u.p.fleet.gws[1].online = True
    rider(u.st).opened(1, NEWER)
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd_commit")] == [1], "фиксация удержания не ушла открывшейся сессии"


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
