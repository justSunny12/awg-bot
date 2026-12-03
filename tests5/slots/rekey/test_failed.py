"""Срывы смены ключей линка (`evt_gateway_rekey_failed`: `not_raised`, `refused`, `timeout`, `restart`) и ожидание
ответа человека на шлюзе без бота (`evt_gateway_answer_awaited` варианта `link`).

Цена ошибки: шлюз не поднял линк на новых ключах, а сервер остался на них — линк без связи до приезда человека;
срыв сказан не тем словом (отказ шлюза как решение человека) или не один раз; посреди переключения сервер
перезапустился и молча остался на ключах, которых у шлюза может не быть; у шлюза без бота человек не узнаёт, что
шлюз ждёт его ответа, а ответ уже дан — уведомление висит.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import reasons

from .._make import link_name
from ..join._make import Session, fields, first_of, link_steps

FAILED, DECLINED = "evt_gateway_rekey_failed", "evt_gateway_rekey_declined"
AWAITED = "evt_gateway_answer_awaited"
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


def _ack(gw, nxt, state, why=None):
    body = {"id": nxt.body["id"], "state": state}
    if why is not None:
        body["why"] = reasons.pack_reason("rekey", reasons.Reason(why))
    return gw.word("link_ack", body)


# ── отказы шлюза ─────────────────────────────────────────────────────────────

def test_a_refusal_with_a_code_is_a_failure_not_a_decision(w):
    """`declined` с кодом причины, отличным от `declined`, — отказ шлюза (`refused`), а не решение человека."""
    gw, s, nxt = _offered(w)
    w.trail.clear()
    s.send(_ack(gw, nxt, "declined", "conf"))
    assert _failed(w) == [("refused", {"slot": 1, "reason": "conf"})]
    assert w.events("slots").of(DECLINED) == []
    assert ("link.slot_rekey", "drop") in link_steps(w, link_name(1))
    assert w.slots.rekey_state(1).stage == "declined"


def test_a_declined_code_is_the_decision_of_a_person(w):
    gw, s, nxt = _offered(w)
    s.send(_ack(gw, nxt, "declined", "declined"))
    assert [fields(e) for e in w.events("slots").of(DECLINED)] == [{"slot": 1}]
    assert _failed(w) == []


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


# ── сроки и перезапуск ───────────────────────────────────────────────────────

def test_no_hello_on_the_new_keys_in_time_brings_the_old_ones_back_once(w):
    gw, s, nxt = _switched(w)
    w.due()
    w.clock.shift(seconds=SWITCH_S - 10)
    w.tick("slots.liveness")
    assert _failed(w) == [], "срок переключения вышел раньше"
    w.trail.clear()
    w.clock.shift(seconds=20)
    w.tick("slots.liveness")
    w.tick("slots.liveness")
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
        w.tick("slots.liveness")
        got = [m for m in s.read() if m.kind == "link_next"]
        if got:
            break
    assert got and got[0].body.get("auto") == "i1"
    s.send(_ack(gw, got[0], "declined", "conf"))
    assert _failed(w) == [] and w.events("slots").of(DECLINED) == []


# ── ожидание ответа на шлюзе без бота ────────────────────────────────────────

def _no_bot_asked(w):
    gw = w.slot(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    s.send(gw.snap(adapters=[]))                    # снимок назвал адаптеры, Telegram среди них нет
    with w.acts():
        started = w.slots.rekey(1)
    nxt = first_of(s.read(), "link_next")
    s.send(_ack(gw, nxt, "asked"))
    return gw, s, nxt, started


def test_a_gateway_without_bot_asking_a_person_is_told_once_with_the_print(w):
    gw, s, nxt, started = _no_bot_asked(w)
    s.send(_ack(gw, nxt, "asked"))
    got = w.events("slots").of(AWAITED)
    assert [(e.variant, fields(e)["slot"]) for e in got] == [("link", 1)], "ожидание на шлюзе — не один раз"
    assert str(got[0].fields["fp"]).startswith(started.rekey.print), "отпечаток ключей не тот, что в карточке"


def test_the_answer_takes_the_awaited_event_down(w):
    gw, s, nxt, started = _no_bot_asked(w)
    w.events("slots").withdrawn.clear()
    s.send(_ack(gw, nxt, "declined", "declined"))
    assert [t for t, _ in w.events("slots").withdrawn] == ["gateway_answer:1:link"], "ответ дан, а ожидание висит"


def test_a_gateway_with_a_bot_asks_in_its_own_chat(w):
    gw = w.slot(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    s.send(gw.snap(adapters=[{"p": "telegram", "handle": "gw_snap_bot", "name": "Gw snap"}]))
    with w.acts():
        w.slots.rekey(1)
    nxt = first_of(s.read(), "link_next")
    s.send(_ack(gw, nxt, "asked"))
    assert w.events("slots").of(AWAITED) == [], "о шлюзе с ботом сервер сказал сам"
