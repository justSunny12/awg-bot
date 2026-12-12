"""Ведение вниз при сбоях связи и памяти базы: несданное слово возврата повторяется тактом тем же номером и очередь
«по одному» не держит; сданное, но не дошедшее — повторяется приветствием тем же номером; вернулся ниже цели (снимок
старше её) — без слова, до цели доводит догон; запись отменённого хода без удержания (возвращённая база) ведению вниз
не мешает.

Цена ошибки: несданный возврат навсегда запирает ведение всех шлюзов; потерянное слово оборачивается ложным «не
вернулся» с кнопкой, отменяющей откат сервера; шлюз, на котором последний ход отменили, остаётся новее сервера.
"""
from __future__ import annotations

from awgbot.agent.updates.store import RUN, Store

from ._make import NEWER, OLDER, VERSION, Fleet, Gw, moment, rider, upd_ack
from .test_fleet_lead_down import FOLLOWED, JOB, LONG_AGO, NOT_BACK, _fleet, _led, _rec, _reverts


def test_a_record_of_a_cancelled_run_without_hold_does_not_stop_the_lead_down(make):
    """Возвращённая база: последний ход отменён (законченный ход остаётся историей), запись шлюза — его, без
    удержания; шлюз с тех пор ушёл вверх и новее выпуска набора."""
    u = make(Gw(1, version=NEWER, since=LONG_AGO))
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r0", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rolled_back", "steps": [],
                         "undo": 0, "revert_failed": [], "at": moment()})
    store.gw_put(1, {"id": "c0", "run": "r0", "why": "fleet", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": "reverted", "hold": False, "at": moment()})
    u.api.check()
    u.st.tick(JOB)
    assert [(s, b["to"]) for s, b in _reverts(u)] == [(1, "v" + VERSION)], "шлюз новее выпуска набора не ведётся вниз"


def test_an_undelivered_revert_is_sent_again_with_its_number_and_holds_nobody_after_it(make, monkeypatch):
    real, cut = Fleet._say, {"on": True}

    def say(self, slot, kind, body):                      # сессия оборвалась на отправке — слово не сдано
        return False if cut["on"] and kind == "upd_revert" else real(self, slot, kind, body)
    monkeypatch.setattr(Fleet, "_say", say)
    u = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO), Gw(2, version=OLDER, since=LONG_AGO), active=2)
    u.st.tick(JOB)
    first = _rec(u, 1)
    assert (first["state"], first["pending"]) == ("reverting", "upd_revert")
    cut["on"] = False
    u.st.tick(JOB)
    [(slot, body)] = _reverts(u)
    assert slot == 1 and body["id"] == first["id"], "несданный возврат не повторён тем же номером"
    assert u.p.fleet.words("upd") == [], "догон начат, пока возврат в пути"
    upd_ack(u.st, 1, body, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd")] == [2], "ведение остальных шлюзов заперто"


def test_a_hello_with_an_undelivered_revert_leaves_it_to_the_tick_once(make, monkeypatch):
    """Несданный возврат шлёт такт, которого будит приветствие; приветствие то же слово вторым не шлёт."""
    real, cut = Fleet._say, {"on": True}

    def say(self, slot, kind, body):
        return False if cut["on"] and kind == "upd_revert" else real(self, slot, kind, body)
    monkeypatch.setattr(Fleet, "_say", say)
    u = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO))
    u.st.tick(JOB)
    first = _rec(u, 1)
    assert first["pending"] == "upd_revert"
    cut["on"] = False
    again = rider(u.st).opened(1, NEWER)
    assert [k for k, _ in again] == [], "несданный возврат уходит и приветствием, и тактом"
    u.st.tick(JOB)
    assert [b["id"] for _, b in _reverts(u)] == [first["id"]], "такт не повторил несданный возврат тем же номером"


def test_hellos_of_a_flapping_session_do_not_put_off_the_silence(make):
    """Сессия рвётся чаще срока: приветствие повторяет слово каждый раз, но полный срок даёт только первый повтор;
    дальше вернувшемуся остаётся минута от момента сессии."""
    u, body = _led(make)
    for _ in range(3):
        u.st.clock.shift(minutes=20)
        u.p.fleet.gws[1].since = u.st.clock.now()
        again = rider(u.st).opened(1, NEWER)
        assert [(k, dict(b)) for k, b in again] == [("upd_revert", body)]
    u.st.tick(JOB)
    assert u.st.events.of(NOT_BACK) == [], "вернувшемуся не дана минута на ответ"
    u.st.clock.shift(minutes=2)
    u.st.tick(JOB)
    told = u.st.events.of(NOT_BACK)
    assert [e.fields["reason"] for e in told] == ["gw_revert_no_answer"], "частые приветствия отложили «не вернулся»"


def test_a_lost_word_repeated_near_the_term_gets_a_full_term(make):
    """Слово сдано, но не дошло; шлюз вышел на связь у самого срока — повтор приветствием для него первое слово:
    полный срок от повтора, а не минута."""
    u, body = _led(make)
    u.st.clock.shift(minutes=29, seconds=30)
    u.p.fleet.gws[1].since = u.st.clock.now()
    assert [k for k, _ in rider(u.st).opened(1, NEWER)] == ["upd_revert"]
    u.st.clock.shift(minutes=5)
    u.st.tick(JOB)
    assert u.st.events.of(NOT_BACK) == [], "повторённому у срока слову не дан срок — ложное «не вернулся»"
    assert _rec(u, 1)["state"] == "reverting"


def _undelivered(make, monkeypatch):
    """Возврат вслед за сервером лёг несданным (сессия оборвалась на отправке); дальше сессия жива."""
    real, cut = Fleet._say, {"on": True}

    def say(self, slot, kind, body):
        return False if cut["on"] and kind == "upd_revert" else real(self, slot, kind, body)
    monkeypatch.setattr(Fleet, "_say", say)
    u = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO))
    u.st.tick(JOB)
    assert _rec(u, 1)["pending"] == "upd_revert"
    cut["on"] = False
    return u


def test_an_undelivered_revert_no_longer_needed_is_dropped_by_the_tick(make, monkeypatch):
    """Пока слово лежало несданным, шлюз перестал быть новее выпуска набора: такт слово не шлёт и снимает запись —
    иначе «возвращается» висит без слова и без итога, а такт будится впустую."""
    u = _undelivered(make, monkeypatch)
    u.p.fleet.gws[1].version = VERSION
    u.st.tick(JOB)
    st = _rec(u, 1)
    assert _reverts(u) == [], "ненужный возврат всё же послан"
    assert (st["state"], st["pending"]) == ("", ""), f"запись залипла: {st}"
    assert u.st.events.of(NOT_BACK) == []


def test_a_hello_at_the_target_settles_an_undelivered_revert_and_its_pending_word(make, monkeypatch):
    u = _undelivered(make, monkeypatch)
    u.p.fleet.gws[1].version = VERSION
    rider(u.st).opened(1, VERSION)
    u.st.tick(JOB)
    st = _rec(u, 1)
    assert _reverts(u) == [] and st["pending"] == "", f"несданное слово пережило итог: {st}"
    assert u.st.events.of(NOT_BACK) == []


def test_a_hello_after_a_lost_revert_sends_it_again_with_its_number(make):
    u, body = _led(make)
    again = rider(u.st).opened(1, NEWER)                  # слово сдано, но не дошло: шлюз вернулся той же версией
    assert [(k, dict(b)) for k, b in again] == [("upd_revert", body)], "приветствие не повторило возврат тем же номером"
    assert u.st.events.of(NOT_BACK) == []


def test_an_answer_below_the_target_is_no_word_and_the_catch_up_leads_it_up(make):
    u, body = _led(make)
    upd_ack(u.st, 1, body, "reverted", version=OLDER)
    assert u.st.events.of(FOLLOWED) == [] and u.st.events.of(NOT_BACK) == [], "возврат ниже цели сказан словом"
    assert _rec(u, 1)["state"] == ""
    u.p.fleet.gws[1].version = OLDER
    rider(u.st).opened(1, OLDER)
    u.st.tick(JOB)
    [(slot, cmd)] = u.p.fleet.words("upd")
    assert slot == 1 and cmd["target"] == "v" + VERSION, "шлюз ниже цели не доведён догоном"


def test_a_hello_below_the_target_settles_the_revert_without_a_word(make):
    u, _body = _led(make)
    u.p.fleet.gws[1].version = OLDER
    rider(u.st).opened(1, OLDER)
    assert u.st.events.of(FOLLOWED) == [] and u.st.events.of(NOT_BACK) == []
    assert _rec(u, 1)["state"] == "" and len(_reverts(u)) == 1
