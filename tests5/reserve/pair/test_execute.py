"""`Pairing.execute` — исполнитель действий над линком пары (`Host(op=LinkAct)`): шаг стороной хоста, исход
`effect:link{LinkDone}` своего вида, отказ шага — кодом, молчащая служба хоста — исключением (движок повторит);
закрытое действие движок второй раз не исполняет."""
from __future__ import annotations

import base64
from dataclasses import replace

import pytest

from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.reserve.fsm import codec
from awgbot.agent.reserve.fsm.table import Host
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.agent.reserve.pair.model import EV_LINK, LinkDone, LinkPeerPut, LinkRekey, LinkRekeyStage, LinkRollback
from awgbot.core.link.model import PairLink

from ._make import (NEW_PEER_PRIV, NEW_PSK, NEW_SELF_PUB, PAIR_CIDR, PAIR_PORT, SID, Rig, TestInviter, link_inviter,
                    to_accepted, to_acceptor_connected)

LINK = PairLink(iface="awgpair", net=PAIR_CIDR, port=PAIR_PORT)   # линк, который называет действие снятия


def _silent(op: str) -> HostRefused:
    return HostRefused(HostRefusal(op=f"link.pair_{op}", code="busy"))


def test_a_rollback_runs_on_the_host_and_answers_link_done(inviter: Rig):
    """Цена ошибки: автомат не узнаёт, что линк снят, — следующее приглашение ставится поверх живого конфига."""
    inviter.pairing.issue()
    calls = len(inviter.host.calls_of("rollback"))
    got = inviter.pairing.execute(LinkRollback(LINK), "pair:e:1:0")
    assert got.kind == EV_LINK
    assert got.body == LinkDone(op="rollback", ok=True)
    assert len(inviter.host.calls_of("rollback")) == calls + 1
    assert inviter.host.calls_of("rollback")[-1]["link"] == LINK, "снят не тот линк, что назван действием"


def test_a_rollback_takes_down_the_link_it_names_whatever_the_state_is(inviter: Rig):
    """Цена ошибки: линк к снятию выводится из нынешнего состояния или настроек — после перезапуска и при подсети не
    из настроек снимается чужой линк, а свой остаётся сиротой."""
    other = replace(LINK, net="203.0.113.4/30", pair_id="0123456789abcdef")
    got = inviter.pairing.execute(LinkRollback(other), "pair:e:3:0")
    assert got.body == LinkDone(op="rollback", ok=True)
    assert [c["link"] for c in inviter.host.calls_of("rollback")] == [other]


def test_a_queued_rollback_keeps_its_link_through_the_queue_codec():
    """Цена ошибки: действие снятия переживает перезапуск в очереди движка без описания линка — снимать нечего."""
    act = Host(LinkRollback(replace(LINK, pair_id="0123456789abcdef")))
    back = codec.load(codec.dump(act))
    assert back == act and isinstance(back.op.link, PairLink)


def test_a_refused_step_answers_its_code_and_text_apart(inviter: Rig):
    """Цена ошибки: отказ исполнителя превращается в «прошло» (автомат идёт дальше без линка) или код теряется в
    тексте — решение по тексту системы."""
    inviter.pairing.issue()
    inviter.host.reset("rollback").raises("rollback", LinkRefused("link_down", "DUMMY tail"))
    got = inviter.pairing.execute(LinkRollback(LINK), "pair:e:2:0")
    assert got.kind == EV_LINK
    body = got.body
    assert (body.op, body.ok, body.code, body.detail) == ("rollback", False, "link_down", "DUMMY tail")


def test_the_same_key_runs_once(inviter: Rig):
    """Цена ошибки: повтор действия (движок исполняет не меньше одного раза) снимает линк или переводит ключи второй
    раз. Один эффект на ключ держит очередь действий движка: действие с записанным исходом к исполнителю больше не
    приходит."""
    inviter.pairing.issue()
    inviter.pairing.cancel()
    inviter.drain()
    assert inviter.pair_view().state == "none" and len(inviter.host.calls_of("rollback")) == 1
    inviter.clock.shift(minutes=5)
    inviter.drain()
    assert len(inviter.host.calls_of("rollback")) == 1, "шаг линка по одному ключу исполнен дважды"


def test_a_rekey_commit_after_the_pair_answers_its_op(inviter: Rig):
    """Цена ошибки: исход перевода линка на новые ключи назван чужим действием — автомат ждёт исхода вечно."""
    link_inviter(inviter)
    got = inviter.pairing.execute(LinkRekey(step="commit"), "pair:e:5:0")
    assert got.kind == EV_LINK and got.body.op == "rekey" and got.body.ok is True
    assert inviter.host.calls_of("rekey")[-1]["step"] == "commit"


def test_the_same_key_runs_once_after_a_restart(inviter: Rig):
    """Цена ошибки: идемпотентность держится в памяти — после перезапуска действие исполняется снова."""
    inviter.pairing.issue()
    inviter.pairing.cancel()
    inviter.drain()
    calls = len(inviter.host.calls_of("rollback"))
    inviter.rebuild()
    inviter.clock.shift(minutes=5)
    inviter.drain()
    assert calls == 1 and len(inviter.host.calls_of("rollback")) == calls


def test_the_key_issue_answers_its_op_with_the_public_key_only(inviter: Rig):
    """Цена ошибки: исход выпуска ключей к `pair_ok` несёт закрытый или общий ключ — он ложится в очередь действий и
    журнал переходов."""
    to_accepted(inviter)
    got = inviter.pairing.execute(LinkRekeyStage(), "pair:e:6:0")
    assert got.kind == EV_LINK and (got.body.op, got.body.ok) == ("rekey_stage", True)
    assert got.body.pub == base64.b64decode(NEW_SELF_PUB).hex()
    assert NEW_PEER_PRIV not in repr(got) and NEW_PSK not in repr(got)


def test_the_envelope_keys_step_answers_its_op_and_carries_no_key(acceptor: Rig):
    """Цена ошибки: исход шага ключей из `pair_ok` назван чужим действием либо несёт сами ключи."""
    inv = to_acceptor_connected(acceptor)
    acceptor.pairing.word_in(inv.ok_word(), sid=SID)
    got = acceptor.pairing.execute(LinkPeerPut(), "pair:e:7:0")
    assert got.kind == EV_LINK and got.body == LinkDone(op="peer_put", ok=True)
    put = acceptor.host.calls_of("peer_put")[-1]
    assert (put["priv"], put["psk"], put["link"].pair_id) == (NEW_PEER_PRIV, NEW_PSK, inv.pair_id)
    assert acceptor.store.peer() is not None, "удачный шаг ключей пару не поставил"


def test_refused_envelope_keys_answer_the_code_and_decide_nothing(acceptor: Rig):
    """Цена ошибки: исполнитель сам закрывает приглашение (решение мимо таблицы — второе закрытие и событие дважды)
    либо отказ шага выглядит успехом и пара пишется без линка."""
    inv = to_acceptor_connected(acceptor)
    acceptor.pairing.word_in(inv.ok_word(), sid=SID)
    acceptor.host.reset("peer_put").raises("peer_put", LinkRefused("link_down", "DUMMY tail"))
    got = acceptor.pairing.execute(LinkPeerPut(), "pair:e:8:0")
    assert (got.body.op, got.body.ok, got.body.code) == ("peer_put", False, "link_down")
    assert acceptor.pair_view().state == "connected" and acceptor.store.peer() is None
    assert not acceptor.fired("T16"), "исполнитель сам прислал автомату слово о срыве"


def test_envelope_keys_without_the_pairing_memory_are_refused_without_the_host(acceptor: Rig):
    """Цена ошибки: шаг ключей без открытого конверта (перезапуск, конверта ещё не было) трогает линк мусором."""
    acceptor.pairing.accept_go(TestInviter(acceptor.clock).token(), True)
    got = acceptor.pairing.execute(LinkPeerPut(), "pair:e:9:0")
    assert (got.body.op, got.body.ok, got.body.code) == ("peer_put", False, "no_memory")
    assert acceptor.host.calls_of("peer_put") == []


def test_a_silent_host_is_an_exception_and_the_action_waits_for_a_retry(inviter: Rig):
    """Цена ошибки: «служба хоста не ответила» становится исходом — автомат считает линк снятым (или отказавшим), хотя
    этого никто не знает."""
    inviter.pairing.issue()
    inviter.host.reset("rollback").raises("rollback", _silent("rollback"))
    with pytest.raises(HostRefused):
        inviter.pairing.execute(LinkRollback(LINK), "pair:e:10:0")
    inviter.host.reset("rollback").raises("rollback", _silent("rollback"))
    inviter.pairing.cancel()
    inviter.drain()
    assert inviter.pair_view().state == "closing" and not inviter.fired("T05r"), "исход записан без ответа хоста"
    tried = len(inviter.host.calls_of("rollback"))
    inviter.host.reset("rollback").answer("rollback", None)
    inviter.clock.shift(seconds=12)
    inviter.drain()
    assert len(inviter.host.calls_of("rollback")) == tried + 1, "действие без исхода не повторено"
    assert inviter.pair_view().state == "none" and inviter.fired("T05r")


def test_a_step_over_a_live_link_without_a_pair_or_an_invitation_is_refused_by_code(inviter: Rig):
    """Цена ошибки: шаг над линком, когда нет ни строки пары, ни приглашения, берёт линк по настройкам — задет чужой
    линк."""
    got = inviter.pairing.execute(LinkRekey(step="commit"), "pair:e:11:0")
    assert (got.body.op, got.body.ok, got.body.code) == ("rekey", False, "no_link")
    assert inviter.host.calls_of("rekey") == []
