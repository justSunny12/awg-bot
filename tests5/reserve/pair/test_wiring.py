"""Сборка подпакета пары и то, что она обещает: оба автомата и их проекции, пара одной фиксацией, слово `pair_ok` от
исполнителя выпуска ключей, закрытие приглашения без шлюзов, слово `pair_wrong` у принявшего."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.wire.pair import words

from ._make import (NEW_PEER_PRIV, NEW_PSK, SID, SID2, Rig, TestAcceptor, _assemble, to_accepted,
                    to_acceptor_connected)

P = "evt_reservePair_invite_progress"


def test_the_build_gives_both_parts_and_registers_both_machines(inviter: Rig):
    """Цена ошибки: сосед читает проекцию пары или администратора второго сервера, а автомата в движке нет."""
    assert inviter.pairing is not None and inviter.peer_admin is not None
    assert inviter.pair_view().state == "none"
    assert inviter.admin_view().named is False
    assert inviter.peer_admin.named() == ()


def test_a_second_build_on_the_same_engine_is_refused(inviter: Rig):
    """Цена ошибки: две памяти сопряжения на процесс — код выводится в одной, сверяется с другой."""
    with pytest.raises(Exception):
        _assemble(inviter)


def test_a_failed_role_write_leaves_no_half_of_a_pair(inviter: Rig):
    """Цена ошибки: строка пары и ключи переезда записаны, а роли администратора второго сервера и состояния пары
    нет — сервер «в паре», которой никто не ведёт."""
    _invited, acc, _box = to_accepted(inviter)
    inviter.identity.reset("peer_admin_put").raises("peer_admin_put", RuntimeError("DUMMY"))
    with pytest.raises(RuntimeError):
        inviter.pairing.word_in(acc.admin_word(), sid=SID)
    inviter.drain()
    assert inviter.store.peer() is None, "строка пары пережила откат"
    assert inviter.keys.gens() == (0, 0), "ключи переезда пережили откат"
    assert inviter.pair_view().state == "accepted" and inviter.pairing.live() is True
    assert inviter.events.of("evt_reservePair_paired") == []
    assert inviter.host.calls_of("rekey") == [], "линк переведён на новые ключи без пары"


def test_the_pairing_secrets_never_reach_the_database(inviter: Rig):
    """Цена ошибки: ключи линка из `pair_ok`, код или ключ сопряжения лежат в очереди действий или строке автомата —
    их читает каждый, кто читает базу или её копию."""
    _invited, acc, _box = to_accepted(inviter)
    text = inviter.db_text()
    sealed = inviter.said_of(words.PairOk)[-1].sealed
    for name, secret in (("общий ключ линка", NEW_PSK), ("закрытый ключ линка", NEW_PEER_PRIV), ("конверт", sealed),
                         ("ключ сопряжения", acc.kp.hex()), ("код", acc.code)):
        assert secret not in text, f"{name} в базе"
    assert all(secret not in repr(inviter.events.emitted) for secret in (NEW_PSK, NEW_PEER_PRIV, sealed, acc.code))


def test_a_new_session_after_the_code_gets_the_same_keys_under_its_own_pairing_key(inviter: Rig):
    """Цена ошибки: принявший переподключился после кода и получил другие ключи линка (или конверт под ключом
    прежней сессии, который ему не открыть) — линк после смены не встанет."""
    invited, acc, box = to_accepted(inviter)
    inviter.pairing.word_in(acc.hello(invited.invite.id), sid=SID2)
    inviter.drain()
    old_kp = acc.kp
    acc.eph_in(inviter.said_of(words.PairEph)[-1])
    assert acc.kp != old_kp, "новая сессия сопряжения — с прежним ключом сопряжения"
    again = acc.open_ok(inviter.said_of(words.PairOk)[-1])
    assert (again.psk, again.priv, again.peer_pub) == (box.psk, box.priv, box.peer_pub)
    assert len(inviter.host.calls_of("rekey_stage")) == 1, "повтор тела выпустил новые ключи"


def test_nobody_has_a_gateway_closes_the_invitation_and_names_the_reason(inviter: Rig):
    """Цена ошибки: принявший без шлюза ждёт кода от пригласившего без шлюза до конца срока приглашения — и никто не
    знает почему."""
    inviter.mine = replace(inviter.mine, gw=False)
    inviter.set(inviter.slots, "list", [])
    invited = inviter.pairing.issue()
    inviter.pairing.word_in(TestAcceptor(gw=False).hello(invited.invite.id), sid=SID)
    inviter.drain()
    assert words.PairRefused(code="nogw") in inviter.said, "принявшему не названа причина"
    refused = [e for e in inviter.events.of(P) if e.variant == "refused"]
    assert len(refused) == 1 and refused[0].fields.get("reason") == "nogw"
    assert refused[0].fields.get("invite") == invited.invite.id
    assert inviter.pairing.live() is False and inviter.pair_view().state == "none"
    assert "rollback" in inviter.host.ops(), "линк приглашения не снят"


def test_one_gateway_on_either_side_is_enough(inviter: Rig):
    """Цена ошибки: сервер без своего шлюза не может стать резервом для сервера со шлюзом."""
    inviter.mine = replace(inviter.mine, gw=False)
    inviter.set(inviter.slots, "list", [])
    invited = inviter.pairing.issue()
    inviter.pairing.word_in(TestAcceptor(gw=True).hello(invited.invite.id), sid=SID)
    inviter.drain()
    assert len(inviter.said_of(words.PairEph)) == 1 and inviter.pair_view().state == "connected"


def test_a_foreign_hello_without_gateways_does_not_close_the_invitation(inviter: Rig):
    """Цена ошибки: слово чужого приглашения закрывает живое."""
    inviter.mine = replace(inviter.mine, gw=False)
    inviter.set(inviter.slots, "list", [])
    inviter.pairing.issue()
    inviter.pairing.word_in(TestAcceptor(gw=False).hello("ffffffffffffffff"), sid=SID)
    inviter.drain()
    assert inviter.pairing.live() is True and inviter.pair_view().state == "waiting"


def test_pair_wrong_tells_the_acceptor_how_many_tries_are_left(acceptor: Rig):
    """Цена ошибки: администратор принявшего не знает, что код у пригласившего не подошёл, и ждёт молча."""
    inv = to_acceptor_connected(acceptor)
    acceptor.pairing.word_in(words.PairWrong(left=2), sid=SID)
    wrong = [e for e in acceptor.events.of(P) if e.variant == "wrong"]
    assert len(wrong) == 1 and wrong[0].fields.get("left") == 2
    assert wrong[0].fields.get("invite") == inv.pair_id
    assert acceptor.pair_view().state == "connected", "слово о неверном коде сменило состояние"
