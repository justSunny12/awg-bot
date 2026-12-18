"""Принятие верного кода без токена бота шлюза, в том числе при перевыпуске команды."""
from ._make import Session, code_for, first_of


def test_a_code_without_a_bot_token_is_accepted(w):
    j = w.issue().join
    gw = w.gws[j.slot]
    eph = first_of(Session(w, gw, j.slot).send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        got = w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))
    assert got.result == "ok"
    assert w.slots.get(j.slot).id == j.slot
    assert w.slots.join(j.slot).state == "accepted"


def test_a_reissued_command_is_accepted_by_the_code(w):
    w.slot(1)
    first = w.issue(kind="replace", slot=1)
    issued = w.issue(kind="replace", slot=1)
    j = issued.join
    assert issued.replaced == first.join.id
    gw = w.gws[j.slot]
    eph = first_of(Session(w, gw, j.slot).send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        assert w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id)).result == "ok"
