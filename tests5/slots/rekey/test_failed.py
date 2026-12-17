"""Срывы смены ключей линка (`evt_gateway_rekey_failed`: `not_raised`, `refused`, `timeout`, `restart`); отказ шлюза —
всегда срыв, причина не названа — `unknown`.

Цена ошибки: шлюз не поднял линк на новых ключах, а сервер остался на них — линк без связи до приезда человека;
отказ шлюза без причины прошёл молча или оставил новые ключи; срыв сказан не один раз; посреди переключения сервер
перезапустился и молча остался на ключах, которых у шлюза может не быть; слово прежнего вида (`asked`) сдвинуло
смену.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.gwchan import reasons

from .._make import link_name, raw_word
from ..join._make import Session, fields, first_of, link_steps

FAILED = "evt_gateway_rekey_failed"
SWITCH_S = 180                                  # после `link_go` — столько ждём `hello` новым ключом (как в 4.2.0)


def _offered(w):
    gw = w.slot(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    with w.acts():
        w.slots.rekey(1)
    nxt = first_of(s.read(), "link_next")
    return gw, s, nxt


def _switched(w):
    """Шлюз согласился, `link_go` ушёл; сторона сервера ещё не переключилась (такт переключения не исполнен)."""
    gw, s, nxt = _offered(w)
    s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    return gw, s, nxt


def _failed(w):
    return [(e.variant, fields(e)) for e in w.events("slots").of(FAILED)]


def _ack(gw, nxt, state, why=None, raw=None):
    body = {"id": nxt.body["id"], "state": state}
    if why is not None:
        body["why"] = reasons.pack_reason("rekey", reasons.Reason(why))
    if raw is not None:
        body["why"] = raw
    return gw.word("link_ack", body)


# ── отказы шлюза ─────────────────────────────────────────────────────────────

def test_a_refusal_with_a_code_is_a_failure(w):
    """`declined` до `link_go` — отказ шлюза (`refused`) с его кодом, новые ключи прочь."""
    gw, s, nxt = _offered(w)
    w.trail.clear()
    s.send(_ack(gw, nxt, "declined", "conf"))
    assert _failed(w) == [("refused", {"slot": 1, "reason": "conf"})]
    assert ("link.slot_rekey", "drop") in link_steps(w, link_name(1))
    assert w.slots.rekey_state(1).stage == "declined"


@pytest.mark.parametrize("raw", [None, {"c": "declined"}, "conf"], ids=["none", "former_code", "not_a_reason"])
def test_a_refusal_without_a_known_reason_is_a_failure_with_unknown(w, raw):
    """Причины нет (повтор отказа, причину которого шлюз не сохранил), код вне перечня или не словарь — тот же
    срыв `refused` с `unknown`: новые ключи прочь, смена не идёт, сервер свободен для новой."""
    gw, s, nxt = _offered(w)
    w.trail.clear()
    s.send(_ack(gw, nxt, "declined", raw=raw))
    assert [(v, f["slot"], f["reason"]) for v, f in _failed(w)] == [("refused", 1, "unknown")]
    steps = link_steps(w, link_name(1))
    assert ("link.slot_rekey", "drop") in steps and ("link.slot_rekey", "commit") not in steps
    got = w.slots.rekey_state(1)
    assert got.stage == "declined" and got.busy is False


def test_a_refusal_without_a_reason_after_the_switch_is_not_raised(w):
    """`declined` без причины после `link_go`: новые ключи прочь, срыв `not_raised` с `unknown`, переключения нет."""
    gw, s, nxt = _switched(w)
    w.trail.clear()
    s.send(_ack(gw, nxt, "declined"))
    assert [(v, f["reason"]) for v, f in _failed(w)] == [("not_raised", "unknown")]
    assert ("link.slot_rekey", "drop") in link_steps(w, link_name(1))
    w.due()
    assert ("link.slot_rekey", "commit") not in link_steps(w, link_name(1)), "переключился после отказа шлюза"


def test_a_gateway_that_did_not_raise_the_new_keys_before_the_switch(w):
    """`declined` после `link_go`, сторона сервера ещё на прежних: новые ключи прочь, срыв `not_raised`."""
    gw, s, nxt = _switched(w)
    w.trail.clear()
    s.send(_ack(gw, nxt, "declined", "link_down"))
    steps = link_steps(w, link_name(1))
    assert ("link.slot_rekey", "drop") in steps and ("link.slot_rekey", "commit") not in steps
    assert _failed(w) == [("not_raised", {"slot": 1, "reason": "link_down"})]
    w.due()
    assert ("link.slot_rekey", "commit") not in link_steps(w, link_name(1)), "переключился после отказа шлюза"


def test_a_refusal_handled_after_the_switch_of_the_server_brings_the_old_keys_back(w):
    """Гонка: отказ шлюза прочитан сессией на прежних ключах, а разобран после переключения стороны сервера (разбор
    ждёт замок переходов, который переключение держит весь свой шаг). Последовательность та же: переключение
    исполнено, затем разобрано слово, прочитанное до закрытия сессии. Прежние ключи назад (`revert`, не `drop`:
    тот стёр бы отложенные прежние, и сервер остался бы на новых), таблица слота заново, срыв один; шлюз приходит
    прежним ключом — о сделанной смене не сказано; срок переключения второго возврата не даёт."""
    from awgbot.agent.slots.model import SlotId
    from awgbot.agent.wire.gwchan.kinds import Message
    gw, s, nxt = _switched(w)
    w.due()
    assert ("link.slot_rekey", "commit") in link_steps(w, link_name(1)) and s.conn.closed
    w.trail.clear()
    ctx = w.built.api._ctx
    ctx.parts.rekey.words().word(SlotId(1), Message("link_ack", {
        "id": nxt.body["id"], "state": "declined", "why": reasons.pack_reason("rekey", reasons.Reason("link_down"))}))
    steps = link_steps(w, link_name(1))
    assert ("link.slot_rekey", "revert") in steps and ("link.slot_rekey", "drop") not in steps, steps
    assert _failed(w) == [("not_raised", {"slot": 1, "reason": "link_down"})]
    assert [int(a["route"].slot) for a in w.trail.of("policy.put")] == [1], "таблица слота после возврата не заново"
    got = w.slots.rekey_state(1)
    assert got.stage == "declined" and got.busy is False
    w.trail.clear()
    back = Session(w, gw, 1)
    back.send(gw.hello())
    assert not back.conn.closed, "сессия шлюза на прежних ключах не принята"
    assert w.events("slots").of("evt_gateway_rekey_done") == [], "смена названа сделанной после возврата"
    w.clock.shift(seconds=SWITCH_S + 10)
    w.tick("slots.terms")
    assert len(_failed(w)) == 1, "о срыве — не один раз"
    assert ("link.slot_rekey", "revert") not in link_steps(w, link_name(1)), "второй возврат по сроку"


# ── сроки и перезапуск ───────────────────────────────────────────────────────

def test_no_hello_on_the_new_keys_in_time_brings_the_old_ones_back_once(w):
    gw, s, nxt = _switched(w)
    w.due()
    w.clock.shift(seconds=SWITCH_S - 10)
    w.tick("slots.terms")
    assert _failed(w) == [], "срок переключения вышел раньше"
    w.trail.clear()
    w.clock.shift(seconds=20)
    w.tick("slots.terms")
    w.tick("slots.terms")
    assert _failed(w) == [("timeout", {"slot": 1})], "о сроке переключения — не один раз"
    assert ("link.slot_rekey", "revert") in link_steps(w, link_name(1))
    assert w.slots.rekey_state(1).busy is False


def test_a_restart_in_the_middle_of_the_switch_brings_the_old_keys_back(w):
    """Шаг старта: что стало со шлюзом посреди переключения, сервер знать не может — прежние ключи на место."""
    gw, s, nxt = _switched(w)
    w2 = w.restart()
    assert _failed(w2) == [("restart", {"slot": 1})]
    assert w2.slots.rekey_state(1).busy is False


def test_a_change_without_asking_fails_silently(make):
    """Смену без вопроса (`auto`) администратор не начинал: её срывы событий не дают (о них скажет строка I1)."""
    from ..join._make import I1_LINE
    w = make(server_i1=I1_LINE)
    gw = w.slot(1)
    w.live(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    for _ in range(12):
        w.clock.shift(hours=6)
        w.live(1)
        w.tick("slots.terms")
        got = [m for m in s.read() if m.kind == "link_next"]
        if got:
            break
    assert got and got[0].body.get("auto") == "i1"
    s.send(_ack(gw, got[0], "declined", "conf"))
    assert _failed(w) == []


# ── слово прежнего вида ──────────────────────────────────────────────────────

def test_an_asked_answer_is_not_a_word_and_changes_nothing(w):
    """`link_ack asked` (сборка, где шлюз спрашивал человека) не по форме: смена ждёт шлюза как прежде, ни шага
    службы хоста, ни события; сессия цела — ответ `ready` в ней же ведёт к переключению."""
    gw, s, nxt = _offered(w)
    w.trail.clear()
    s.send(raw_word(gw, "link_ack", {"id": nxt.body["id"], "state": "asked"}))
    got = w.slots.rekey_state(1)
    assert got.stage == "staged" and got.busy is True
    assert link_steps(w, link_name(1)) == [] and w.events("slots").kinds() == []
    assert not s.conn.closed
    assert first_of(s.send(_ack(gw, nxt, "ready")), "link_go").body["id"] == nxt.body["id"]
