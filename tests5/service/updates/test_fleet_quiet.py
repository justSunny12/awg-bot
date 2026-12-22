"""Такт набора без дела не идёт: ожидание шлюза вне хода держит такт, пока его сессия открыта; шлюз без сессии
посреди своей команды держит очередь вне хода и ход, начатый тем временем, не дольше `LOST_AFTER_S` от обрыва — такт
нужен, чтобы отметить обрыв и чтобы по сроку отпустить очередь, а внутри срока не нужен; после неудавшегося отката такт шлюзам не
нужен. Решение из потока слушателя канала говорится сразу. Вернувшийся шлюз хода дополняет слово хода; старт хода —
поход на GitHub в счёт отметки проверки; поля и действия без дела убраны из договора.

Цена ошибки: шлюз, который не вернётся, навсегда держит такт — чтение службы хоста и опрос каналов слотов раз в 30 с;
второй шлюз ждёт возвращения первого вечно или, наоборот, получает команду, пока первый ещё ставится (сессия рвётся
ровно тогда, когда установщик шлюза останавливает агент); уведомление о догоне теряется перезапуском до такта; сообщение хода стоит со
старым «шлюз пропал», пока не случится другой повод; кнопка хода ходит на GitHub мимо правила «не чаще интервала».
"""
from __future__ import annotations

import itertools
from datetime import timedelta

import pytest

from awgbot.agent.updates import events as updates_events
from awgbot.agent.updates import model as updates_model
from awgbot.agent.updates._fleet import order, outside, plan
from awgbot.agent.updates._fleet.common import LOST_AFTER_S
from awgbot.agent.updates._fleet.state import gw
from awgbot.agent.updates.store import CHECKED, RUN, Store
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, accept_apply, bare, moment, rider, upd_ack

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
    """Команда в пути без сессии: обрыв отмечает первый такт, дальше до конца срока `LOST_AFTER_S` такт не нужен."""
    u = _stand(make, record)
    assert _quiet(u)[0] == 0, "ожидание шлюза без сессии держит такт"


def test_after_a_failed_rollback_a_hold_in_session_does_not_hold_the_tick(make):
    u = _stand(make, {"run": "r1", "state": "done", "hold": True}, online=True)
    Store(u.st.kernel).put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "state": "rollback_failed", "steps": [],
                                      "undo": 0, "revert_failed": [1]})
    assert _quiet(u)[0] == 0, "после неудавшегося отката удержание шлюза держит такт"


def _first_of_two(make, kind: str):
    """Два шлюза, которых набор ведёт вне хода: следование вверх за сервером (`follow`) или возврат вслед за ним
    (`back`, резервный первым). Ответ — стенд, слот первой команды, вид слова и чтение слотов, получивших слово."""
    if kind == "follow":
        u = make(Gw(1, version=OLDER), Gw(2, version=OLDER))
        word, versions = "upd", (OLDER, VERSION)
    else:
        long_ago = T0 - timedelta(hours=1)
        u = make(Gw(1, version=NEWER, since=long_ago), Gw(2, version=NEWER, since=long_ago), active=1)
        word, versions = "upd_revert", (OLDER, VERSION, NEWER)
    for v in versions:
        u.p.gh.add(v)
    u.api.check()
    u.st.tick(JOB)
    u.st.tick(JOB)

    def sent() -> list[int]:
        return [s for s, _ in u.p.fleet.words(word)]
    assert len(sent()) == 1, "команды вне хода — не по одному"
    return u, sent()[0], word, sent


@pytest.mark.parametrize("kind", ["follow", "back"])
def test_a_gateway_gone_mid_command_holds_the_queue_until_the_lost_deadline(make, kind):
    """Вне хода — строго по одному, как в ходе: шлюз посреди своей команды держит очередь и без сессии, но не дольше
    `LOST_AFTER_S` от обрыва; внутри срока такт не нужен (служба хоста не читается), конец срока будит его сам;
    отпущенная очередь не держит такт, пока шлюз не на связи; вернувшийся шлюз снимает обе отметки."""
    u, first, word, sent = _first_of_two(make, kind)
    other = 2 if first == 1 else 1
    c = u.api._c
    u.p.fleet.gws[first].online = False
    rider(u.st).closed(first)
    due = u.st.tick(JOB)                                 # обрыв отмечен
    assert sent() == [first], "второй шлюз получил команду, пока первый ставится"
    assert due == c.clock.moment(c.clock.now() + timedelta(seconds=LOST_AFTER_S)), "конец срока такт не будит"
    u.st.clock.shift(seconds=LOST_AFTER_S - 60)
    before = _reads(u)
    u.st.tick(JOB)
    assert sent() == [first] and _reads(u) == before, "внутри срока такт шёл или очередь отпущена раньше срока"
    u.st.clock.shift(seconds=60)
    u.st.tick(JOB)
    assert sent() == [first, other], "очередь за пропавшим шлюзом не отпущена по сроку"
    (_s, body), = [w for w in u.p.fleet.words(word) if w[0] == other]
    if kind == "follow":
        upd_ack(u.st, other, body, "done", version=VERSION)
    else:
        upd_ack(u.st, other, body, "reverted", version=VERSION)
    u.p.fleet.gws[other].version = VERSION
    u.st.tick(JOB)
    before = _reads(u)
    u.st.tick(JOB)
    assert _reads(u) == before, "отпущенная очередь держит такт, пока шлюз не на связи"
    u.p.fleet.gws[first].online = True
    rider(u.st).opened(first, OLDER if kind == "follow" else NEWER)
    st = gw(c, first)
    assert not st.get("off_since") and not st.get("freed"), "вернувшийся шлюз несёт отметки обрыва"


def _wakes(u) -> int:
    return u.st.sched.requests.count(("wake", JOB, 0, 0))


@pytest.mark.parametrize("kind", ["follow", "back"])
def test_a_gateway_gone_mid_command_outside_holds_a_run_started_meanwhile(make, kind):
    """Ход, начатый, пока шлюз без сессии посреди своей команды вне хода, ждёт его тем же правилом, что очередь вне
    хода: ни команды хода другому шлюзу, ни ступени сервера до срока `LOST_AFTER_S` от обрыва (окно — от обрыва, а не
    от старта хода); по сроку ход идёт дальше. Закрытие сессии будит такт и у сданного возврата."""
    u, first, _word, _sent = _first_of_two(make, kind)
    other = 2 if first == 1 else 1
    c = u.api._c
    if kind == "follow":
        u.p.gh.add(NEWER)
    accept_apply(u.p)
    u.p.fleet.gws[first].online = False
    wakes = _wakes(u)
    rider(u.st).closed(first)
    assert _wakes(u) > wakes, "закрытие сессии посреди команды не разбудило такт"
    u.st.tick(JOB)                                       # обрыв отмечен вне хода
    u.st.clock.shift(minutes=5)
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)

    def run_words() -> list[int]:
        return [s for s, b in u.p.fleet.words("upd") if s == other]
    assert run_words() == [], "ход дал команду второму шлюзу, пока первый ставится"
    assert u.p.host.calls_of("update.apply") == [], "ступень сервера пошла, пока шлюз ставится"
    wait = u.api.plan().wait
    assert wait is not None and wait.why == "outside" and wait.slot == first
    u.st.clock.shift(seconds=LOST_AFTER_S - 5 * 60 - 60)
    u.st.tick(JOB)
    assert run_words() == [] and u.p.host.calls_of("update.apply") == [], "ход отпустил шлюз раньше срока"
    u.st.clock.shift(seconds=60)
    u.st.tick(JOB)
    if kind == "follow":
        assert run_words() == [other], "по сроку ход не дал команду следующему шлюзу"
    else:
        assert len(u.p.host.calls_of("update.apply")) == 1, "по сроку ступень сервера не пошла"
    assert gw(c, first).get("freed"), "отпуск по сроку не отмечен в записи шлюза"


def test_a_handed_in_revert_after_the_server_holds_the_run_while_the_gateway_is_online(make):
    """Сданный возврат вслед за сервером у шлюза на связи держит ход до ответа (причина стоянки — версия, на которую
    он возвращается); ответ `reverted` — ход идёт дальше."""
    u, first, _word, _sent = _first_of_two(make, "back")
    accept_apply(u.p)
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd") == [] and u.p.host.calls_of("update.apply") == [], \
        "ход пошёл, пока шлюз возвращается вслед за сервером"
    wait = u.api.plan().wait
    assert wait is not None and wait.why == "outside" and wait.slot == first
    assert bare(wait.target) == VERSION, f"причина стоянки называет не версию возврата: {wait.target!r}"
    (_s, body), = u.p.fleet.words("upd_revert")
    upd_ack(u.st, first, body, "reverted", version=VERSION)
    u.p.fleet.gws[first].version = VERSION
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd")] == [first], "после ответа ход не повёл вернувшийся шлюз"


def test_a_revert_not_yet_handed_in_neither_holds_the_run_nor_wakes_on_close(make):
    """Возврат вслед за сервером, ещё не сданный в сессию (`pending`), — не «посреди своей команды»: ход идёт сразу,
    а закрытие сессии такт не будит (повторить слово ход всё равно не стал бы)."""
    u = make(Gw(1), Gw(2))
    for v in (VERSION, NEWER):
        u.p.gh.add(v)
    u.api.check()
    record = {"id": "c1", "run": "", "why": "back", "target": "v" + VERSION, "prev": "v" + NEWER,
              "state": "reverting", "pending": "upd_revert", "at": moment()}
    Store(u.st.kernel).gw_put(1, record)
    u.p.fleet.gws[1].online = False
    wakes = _wakes(u)
    rider(u.st).closed(1)
    assert _wakes(u) == wakes, "закрытие сессии у несданного возврата разбудило такт"
    u.p.fleet.gws[1].online = True
    Store(u.st.kernel).gw_put(1, record)
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    assert u.p.fleet.order(), "несданный возврат держит ход"
    wait = u.api.plan().wait
    assert wait is None or wait.why != "outside"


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
_OFF = ("", "fresh", "freed")                           # обрыв не отмечен; отмечен внутри срока; очередь отпущена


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
    for state, (hold, pending), nxt, mine, run_state, online, age, off in itertools.product(
            _STATES, _FLAGS, _NEXT, (False, True), _RUNS, (False, True), _AGES, _OFF):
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
               "next_at": at, "final": False, "tries": 1 if nxt else 0,
               "off_since": {"": "", "fresh": moment(), "freed": moment(T0 - timedelta(minutes=20))}[off]}
        if off == "freed":
            rec["freed"] = True
        if not online:
            rec["kept"] = True                            # оставшееся удержание ждёт приветствия, такт не держит
        store.gw_put(1, rec)
        if outside.needs_tick(c):
            continue
        cases += 1
        before = store.gw(1)
        out = order.tick(c, False, None, plan.once(c))
        case = (state, hold, pending, nxt, mine, run_state, online, age, off)
        assert not out.send and not out.emits and not out.server, f"такт без надобности действует: {case}"
        assert store.gw(1) == before, f"такт без надобности меняет запись шлюза: {case}"
    assert cases > 900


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
