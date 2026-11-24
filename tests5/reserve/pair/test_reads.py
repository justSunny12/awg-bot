"""Чтения `Pairing`: `invite`, `live`, `role`, `pairing_link`; пересборка посреди сопряжения."""
from __future__ import annotations

from awgbot.agent.reserve.pair.model import INVITE_S
from awgbot.agent.wire.pair import words

from ._make import (CHANNEL_PORT, INVITER4, SID, Rig, TestAcceptor, TestInviter, link_acceptor, link_inviter, make,
                    to_accepted, to_acceptor_connected, to_connected)


def test_nothing_going_on_reads_as_none(inviter: Rig):
    """Цена ошибки: сервер без приглашения и пары выглядит сопрягающимся — сторож обновления держит обновление."""
    assert inviter.pairing.invite() is None
    assert inviter.pairing.live() is False
    assert inviter.pairing.role() is None
    assert inviter.pairing.pairing_link() is None


def test_the_invitation_resource_follows_the_pairing(inviter: Rig):
    """Цена ошибки: экран приглашения показывает не то состояние или не тот срок."""
    invited = inviter.pairing.issue()
    got = inviter.pairing.invite()
    assert (got.id, got.role, got.state, got.sessions) == (invited.invite.id, "inviter", "waiting", 0)
    assert got.expires == inviter.clock.clock.after(INVITE_S)
    assert got.refused_peer == "" and got.refused_version == ""


def test_live_is_waiting_connected_or_accepted(inviter: Rig, acceptor: Rig):
    """Цена ошибки: сторож обновления пропускает обновление посреди сопряжения (или держит его после пары)."""
    inviter.pairing.issue()
    assert inviter.pairing.live() is True
    to_acceptor_connected(acceptor)
    assert acceptor.pairing.live() is True
    other = make(inviter.tmp_path, role="inviter", name="x")
    to_accepted(other)
    assert other.pair_view().state == "accepted" and other.pairing.live() is True


def test_live_is_false_once_linked(inviter: Rig):
    """Цена ошибки: после пары сторож обновления думает, что идёт сопряжение, и держит обновление вечно."""
    link_inviter(inviter)
    assert inviter.pairing.live() is False


def test_the_role_follows_the_invitation_then_the_pair_row(inviter: Rig, acceptor: Rig):
    """Цена ошибки: сеанс слушает, когда должен набирать (или наоборот) — сопряжение и пара не встают."""
    inviter.pairing.issue()
    assert inviter.pairing.role() == "inviter"
    link_inviter(make(inviter.tmp_path, role="inviter", name="z"))
    acceptor.pairing.accept_go(TestInviter(acceptor.clock).token(), True)
    assert acceptor.pairing.role() == "acceptor"
    linked = make(acceptor.tmp_path, role="acceptor", name="w")
    link_acceptor(linked)
    assert linked.pairing.role() == "acceptor", "роль после пары — не по строке пары"
    linked.pairing.unpair()
    assert linked.pairing.role() is None


def test_the_inviter_pairing_link_is_its_30_address_and_the_channel_port(inviter: Rig):
    """Цена ошибки: пригласивший слушает не там, куда стучится принявший."""
    inviter.pairing.issue()
    link = inviter.pairing.pairing_link()
    assert link is not None
    assert (link.addr, int(link.port), link.hello) == (INVITER4, CHANNEL_PORT, None)
    assert len(link.key) == 32


def test_the_channel_port_follows_the_setting(tmp_path):
    """Цена ошибки: порт канала из настройки не действует — сеанс слушает не там, где разрешил файервол."""
    rig = make(tmp_path, role="inviter", settings={"reserve.pair_channel_port": 9123})
    rig.pairing.issue()
    assert int(rig.pairing.pairing_link().port) == 9123


def test_both_sides_sign_the_pairing_session_with_the_same_key(tmp_path):
    """Цена ошибки: стороны подписывают сессию сопряжения разными ключами — каждое слово отвергается, сопряжение не
    начинается никогда."""
    a = make(tmp_path, role="inviter", name="a")
    b = make(tmp_path, role="acceptor", name="b", clock=a.clock)
    invited = a.pairing.issue()
    b.pairing.accept_go(invited.token, True)
    ka, kb = a.pairing.pairing_link(), b.pairing.pairing_link()
    assert ka is not None and kb is not None
    assert ka.key == kb.key, "ключи подписи сессии сопряжения у сторон разные"
    assert (ka.addr, ka.port) == (kb.addr, kb.port), "принявший стучится не туда, где слушает пригласивший"


def test_the_pairing_key_is_not_in_the_repr(inviter: Rig):
    """Цена ошибки: ключ подписи сессии сопряжения попадает в журнал строкой ответа."""
    inviter.pairing.issue()
    link = inviter.pairing.pairing_link()
    assert link.key.hex() not in repr(link) and repr(link.key) not in repr(link)


def test_no_pairing_link_once_linked(inviter: Rig, acceptor: Rig):
    """Цена ошибки: после пары сеанс продолжает вести сессию сопряжения на ключах приглашения."""
    link_inviter(inviter)
    link_acceptor(acceptor)
    assert inviter.pairing.pairing_link() is None and acceptor.pairing.pairing_link() is None


def test_after_a_restart_the_acceptor_has_no_pairing_link_until_it_connects_again(acceptor: Rig):
    """Цена ошибки: после перезапуска принявший стучится с `pair_hello` без памяти сопряжения (код не вывести), либо
    то же приглашение больше не принимается."""
    inv = TestInviter(acceptor.clock)
    token = inv.token()
    acceptor.pairing.accept_go(token, True)
    acceptor.rebuild()
    assert acceptor.pairing.pairing_link() is None, "после перезапуска сессия сопряжения без памяти"
    acceptor.pairing.accept_go(token, True)
    link = acceptor.pairing.pairing_link()
    assert link is not None and link.hello is not None and link.hello.pair == inv.pair_id


def test_after_a_restart_an_old_session_code_does_not_pair_and_a_new_session_does(inviter: Rig):
    """Цена ошибки: секреты сопряжения пережили перезапуск (лежат на диске) — или после перезапуска сопряжение нельзя
    начать заново."""
    _invited, acc = to_connected(inviter)
    inviter.rebuild()
    assert inviter.pairing.code_in(acc.code).result != "ok", "код прежней сессии принят после перезапуска"
    assert inviter.pair_view().state != "accepted"
    fresh = TestAcceptor()
    inviter.pairing.word_in(fresh.hello(acc.pair_id), sid="sid-new")
    inviter.drain()
    fresh.eph_in(inviter.said_of(words.PairEph)[-1])
    assert inviter.pairing.code_in(fresh.code).result == "ok"


def test_after_a_restart_the_acceptor_cannot_open_pair_ok(acceptor: Rig):
    """Цена ошибки: после перезапуска принявший ставит ключи из конверта, которого он не открывал (ключа сопряжения в
    памяти нет)."""
    inv = to_acceptor_connected(acceptor)
    acceptor.rebuild()
    acceptor.pairing.word_in(inv.ok_word(), sid=SID)
    acceptor.drain()
    assert acceptor.host.calls_of("peer_put") == [] and acceptor.store.peer() is None
