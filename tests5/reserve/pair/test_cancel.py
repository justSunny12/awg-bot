"""`Pairing.cancel` («⬅️ Отменить»): приглашение и подключение к чужому закрываются, линк снят; номер из-под
сообщения; строки `pair.T05`, `T06`."""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.reserve.pair.facts import CLOSE_S
from awgbot.agent.wire.pair import words

from ._make import PAIR_CIDR, Rig, TestInviter, net30, refusal_code, to_acceptor_connected, to_connected

OTHER4 = "203.0.113.5"                                   # адрес принявшего в /30 не из настроек этого сервера


def test_cancel_drops_the_invitation_and_its_link(inviter: Rig):
    """Цена ошибки: «Отменить» оставляет линк приглашения под карантином — по старой строке ещё подключаются."""
    invited = inviter.pairing.issue()
    got = inviter.pairing.cancel(invited.invite.id)
    inviter.drain()
    assert got.id == invited.invite.id
    assert inviter.pairing.invite() is None and inviter.pairing.live() is False
    assert inviter.pair_view().state == "none"
    assert "rollback" in inviter.host.ops(), "линк приглашения не снят"
    assert inviter.fired("T05"), f"не по строке T05: {inviter.rules()}"


def test_cancel_with_a_live_session_tells_the_acceptor(inviter: Rig):
    """Цена ошибки: принявший с живой сессией ждёт кода от отменённого приглашения."""
    to_connected(inviter)
    inviter.pairing.cancel()
    inviter.drain()
    assert inviter.said_of(words.PairRefused), "принявшему по живой сессии не сказано, что приглашения нет"
    assert inviter.pair_view().state == "none"


def test_the_acceptor_cancel_drops_its_link_and_says_nothing(acceptor: Rig):
    """Цена ошибки: отмена подключения у принявшего оставляет линк к чужому серверу (или шлёт ему слово, которого
    прежний выпуск не слал)."""
    to_acceptor_connected(acceptor)
    said = len(acceptor.said)
    acceptor.pairing.cancel()
    acceptor.drain()
    assert acceptor.pairing.invite() is None and acceptor.pair_view().state == "none"
    assert "rollback" in acceptor.host.ops(), "линк принявшего не снят"
    assert acceptor.said[said:] == [], "принявший сказал второй стороне слово при отмене"
    assert acceptor.fired("T05")


def test_cancel_under_another_message_is_foreign_and_keeps_the_invitation(inviter: Rig):
    """Цена ошибки: кнопка под сообщением прежнего приглашения закрывает новое."""
    invited = inviter.pairing.issue()
    with pytest.raises(Exception) as got:
        inviter.pairing.cancel("ffffffffffffffff")
    assert refusal_code(got.value) == "foreign"
    assert inviter.pairing.invite().id == invited.invite.id and inviter.pairing.live() is True
    assert "rollback" not in inviter.host.ops()


def test_cancel_without_an_invitation_is_gone_and_writes_nothing(inviter: Rig, acceptor: Rig):
    """Цена ошибки: повторная отмена падает непонятной ошибкой или снимает чужой линк."""
    with pytest.raises(Exception) as got:
        inviter.pairing.cancel()
    assert refusal_code(got.value) == "gone"
    assert inviter.host_writes() == [] and inviter.rules() == []
    inv = TestInviter(acceptor.clock)
    acceptor.pairing.accept_go(inv.token(), True)
    acceptor.pairing.cancel()
    with pytest.raises(Exception) as again:
        acceptor.pairing.cancel()
    assert refusal_code(again.value) == "gone", "вторая отмена не «приглашения нет»"


# ── какой линк снимается ─────────────────────────────────────────────────────
def _joined_on_another_net(acceptor: Rig) -> None:
    acceptor.pairing.accept_go(TestInviter(acceptor.clock).token(peer_addr=OTHER4), True)
    assert net30(OTHER4) != PAIR_CIDR


def _nets(rig: Rig) -> list[str]:
    return [str(c["link"].net) for c in rig.host.calls_of("rollback")]


def test_the_acceptor_link_of_a_closed_invitation_comes_down_by_its_own_net_after_a_restart(acceptor: Rig):
    """Цена ошибки: процесс перезапущен между закрытием подключения и снятием линка — снимается подсеть из настроек,
    линк принявшего под карантином остаётся."""
    _joined_on_another_net(acceptor)
    acceptor.pairing.cancel()
    acceptor.rebuild()
    acceptor.drain()
    assert _nets(acceptor) == [net30(OTHER4)], "после перезапуска снят не линк принявшего"
    assert acceptor.pair_view().state == "none" and acceptor.fired("T05r")


def test_a_connection_cut_by_a_restart_closes_with_its_own_link(acceptor: Rig):
    """Цена ошибки: подключение, оборванное перезапуском (памяти сопряжения нет), закрывается чужим линком или
    вовсе без снятия — подсеть принявшего знала только память процесса."""
    _joined_on_another_net(acceptor)
    acceptor.rebuild()
    acceptor.pairing.cancel()
    acceptor.drain()
    assert _nets(acceptor) == [net30(OTHER4)]


def test_the_retry_by_deadline_takes_down_the_same_invitation_link(acceptor: Rig):
    """Цена ошибки: повтор снятия по сроку закрытия называет другой линк, чем само закрытие."""
    _joined_on_another_net(acceptor)
    acceptor.host.reset("rollback").raises("rollback", HostRefused(HostRefusal(op="link.pair_rollback", code="busy")))
    acceptor.pairing.cancel()
    acceptor.drain()
    acceptor.rebuild()
    acceptor.clock.shift(seconds=CLOSE_S + 1)
    acceptor.drain()
    assert acceptor.fired("T05d"), f"срок закрытия не по строке T05d: {acceptor.rules()}"
    acceptor.host.reset("rollback").answer("rollback", None)
    acceptor.clock.shift(seconds=CLOSE_S + 1)
    acceptor.drain()
    nets = _nets(acceptor)
    assert nets and set(nets) == {net30(OTHER4)}, f"повтор по сроку снял не линк принявшего: {nets}"
