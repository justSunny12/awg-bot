"""Снимок фактов `quorum_lead` у сервера: каждое поле — по определению договора (`model.LeadFacts`)."""
from __future__ import annotations

from dataclasses import replace
from typing import get_args

import pytest

from awgbot.agent.quorum.model import Off
from awgbot.agent.reserve.fsm.views import OutState
from awgbot.agent.wire.quorum.nodes import MAX_SLOT

from ._make import ME, PEER, PeerSt, make

GONE = ("pointing", "handing", "confirming", "away")


def codes(rig) -> list[str]:
    return [o.code for o in rig.facts().off]


@pytest.mark.parametrize("back", ("idle", "releasing_peer", "relaying"))
@pytest.mark.parametrize("out", get_args(OutState))
def test_away_and_leader_follow_the_move_and_the_return_relay(tmp_path, out, back):
    """Цена ошибки: ответчик считает себя лидером, когда шлюзам уже сказано про второй сервер, — и огораживается."""
    rig = make(tmp_path)
    rig.put("out", state=out)
    rig.put("back", state=back)
    x = rig.facts()
    gone = out in GONE and back == "idle"
    assert (x.q2, x.leader, x.out) == (gone, not gone, out)


@pytest.mark.parametrize("key, state, busy", [
    ("out", "home", False), ("out", "away", False), ("out", "preparing", True), ("out", "confirming", True),
    ("back", "asking", True), ("back", "relaying", True),
    ("in", "serving", False), ("in", "opening", True), ("in", "releasing", True),
])
def test_busy_is_a_move_in_any_of_three_projections(tmp_path, key, state, busy):
    """Цена ошибки: состав меняется посреди хода, и счёт голосов идёт по составу, которого шлюзы не знают."""
    rig = make(tmp_path)
    rig.put(key, state=state)
    assert rig.facts().busy is busy


def test_a_slot_above_the_limit_and_an_unusable_slot_are_not_members(tmp_path):
    """Цена ошибки: узел без адреса зонда в составе — порог, которого не набрать."""
    rig = make(tmp_path)
    rig.gateways(1, 59, unusable=(3,))
    x = rig.facts()
    assert x.members is not None and x.members.form.members == ("a", "b", "a1")
    assert x.gw_names == ((1, "gw1"),)                    # имена — только шлюзам состава
    assert Off("slot", slot=59) in x.off
    assert not [o for o in x.off if o.code == "slot" and o.slot != 59]


def test_members_are_none_without_a_pair(tmp_path):
    rig = make(tmp_path, paired=False)
    x = rig.facts()
    assert (x.paired, x.side, x.members, x.leader, x.peer, x.gw_names) == (False, None, None, False, "", ())


def test_keys_reason_stands_only_for_gateways_with_keys_never_confirmed(tmp_path):
    """Цена ошибки: кворум выключается на каждой смене многочлена — либо включён без ключей у держателей."""
    rig = make(tmp_path)
    rig.poly(ok=False)
    rig.side.tick()
    assert "keys" in codes(rig), "шлюз есть, ключи не подтверждены ни сейчас, ни прежде"
    rig.poly(ok=True)
    assert "keys" not in codes(rig) and not rig.data().keys_ok, "подтверждены сейчас"
    rig.side.tick()
    rig.poly(ok=False)
    assert rig.data().keys_ok and "keys" not in codes(rig), "были подтверждены хоть раз"


def test_keys_reason_is_absent_without_gateways(tmp_path):
    rig = make(tmp_path, gateways=())
    rig.side.tick()
    assert rig.data().mine is not None and "keys" not in codes(rig)
    assert not rig.facts().keys_confirmed


@pytest.mark.parametrize("poly, fit", [("fit", True), ("threshold", False), ("generation", False),
                                       ("holders", False), ("none", False)])
def test_the_quorum_key_fits_a_line_with_gateways_only_as_the_rule_asks(tmp_path, poly, fit):
    """Цена ошибки: многочлен не под порог остаётся — шлюзы не соберут ключ; годный пересоздаётся каждым тактом."""
    rig = make(tmp_path)
    if poly == "fit":
        rig.poly()
    elif poly == "threshold":
        rig.poly(t=3)
    elif poly == "generation":
        rig.poly(m=4)
    elif poly == "holders":
        rig.poly(extra=(7,), t=2)
    assert rig.facts().qkeys_fit is fit


@pytest.mark.parametrize("poly, fit", [("none", True), ("left", False)])
def test_the_quorum_key_fits_a_line_without_gateways_only_when_absent(tmp_path, poly, fit):
    rig = make(tmp_path, gateways=())
    if poly == "left":
        rig.poly(t=2, extra=(1,))
    assert rig.facts().qkeys_fit is fit


def test_peer_idle_needs_a_status_newer_than_the_adoption_and_one_line(tmp_path):
    """Цена ошибки: отъезд по принятой эпохе кончается дома по слову, сказанному до того, как она взяла моих."""
    rig = make(tmp_path).lead()
    before = rig.clock.moment()
    rig.shift(5)
    rig.see("b", e=rig.jrn.epoch + 2)
    assert rig.data().adopted is not None
    rig.put("session", peer_st=PeerSt("idle"), peer_st_at=before)
    assert not rig.facts().peer_idle, "`st` пришло до принятия эпохи"
    rig.shift(5)
    rig.put("session", peer_st_at=rig.clock.moment())
    assert rig.facts().peer_idle
    rig.put("session", line_peer="5.1")
    assert not rig.facts().peer_idle, "сессия закрыта словом `need_release`: `st` устарело"
    rig.put("session", line_peer="", peer_st=PeerSt("serving"))
    assert not rig.facts().peer_idle


def test_peer_idle_is_false_without_an_adopted_epoch(tmp_path):
    rig = make(tmp_path).lead()
    rig.shift(5)
    rig.put("session", peer_st=PeerSt("idle"), peer_st_at=rig.clock.moment())
    assert not rig.facts().peer_idle


@pytest.mark.parametrize("role, letter", [("inviter", "a"), ("acceptor", "b")])
def test_an_unnamed_server_is_called_by_its_line(tmp_path, role, letter):
    rig = make(tmp_path, role=role)
    assert (rig.facts().me, rig.facts().side, rig.facts().peer) == (ME, letter, PEER)
    rig.me = ""
    assert rig.facts().me == letter


def test_neighbour_answers_go_into_the_snapshot_as_they_are(tmp_path):
    rig = make(tmp_path)
    x = rig.facts()
    assert (x.peer_alive, x.fleet, x.code_box) == (True, False, True)
    assert (x.guest, x.waiting, x.hook_foreign, x.tail_moved) == (False, False, False, False)
    rig.session.reset("alive").answer("alive", False)
    rig.updates.reset("running").answer("running", True)
    rig.keys.reset("code_box").answer("code_box", None)
    x = rig.facts()
    assert (x.peer_alive, x.fleet, x.code_box) == (False, True, False)


def test_release_reason_and_overlaps_are_reasons_by_code(tmp_path):
    rig = make(tmp_path).up()
    rig.put("session", line_peer="5.1")
    rig.nets = ("192.0.2.0/24",)
    assert [o.wire() for o in rig.facts().off] == ["overlap:192.0.2.0/24", "release"]


def test_broken_timing_is_a_reason_and_the_digits_come_from_settings(tmp_path):
    rig = make(tmp_path, settings={"reserve.quorum.up_seconds": 20, "reserve.quorum.port": 4711})
    x = rig.facts()
    assert (x.timing.up_s, x.timing.port) == (20, 4711)
    assert Off("timing", rule="up") in x.off


def test_the_last_slot_of_the_probe_plan_is_a_member(tmp_path):
    rig = make(tmp_path)
    rig.gateways(MAX_SLOT, MAX_SLOT + 1)
    x = rig.facts()
    assert x.members.form.members == ("a", "b", f"a{MAX_SLOT}") and x.members.form.g == 1
    assert [o.slot for o in x.off if o.code == "slot"] == [MAX_SLOT + 1]


def test_keys_are_not_confirmed_by_a_polynomial_without_holders(tmp_path):
    rig = make(tmp_path)
    rig.poly()
    assert rig.facts().keys_confirmed
    rig.qk = replace(rig.qk, holders=())
    assert not rig.facts().keys_confirmed


def test_peer_idle_is_not_taken_from_a_status_of_the_adoption_second(tmp_path):
    """`st` той же секунды могло прийти и до принятия эпохи: следующее скажет то же."""
    rig = make(tmp_path).lead()
    rig.see("b", e=rig.jrn.epoch + 2)
    rig.put("session", peer_st=PeerSt("idle"), peer_st_at=rig.data().adopted.at)
    assert not rig.facts().peer_idle


def test_the_peer_status_and_the_confirmed_members_go_into_the_snapshot(tmp_path):
    rig = make(tmp_path)
    assert rig.facts().peer_st is None and not rig.facts().acked
    st = PeerSt("serving")
    rig.put("session", peer_st=st, peer_st_at=rig.clock.moment())
    rig.up()
    x = rig.facts()
    assert x.peer_st is st and x.acked
