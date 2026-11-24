"""`Pairing.code_in`: код сопряжения из чата пригласившего — форма, ожидание, попытки и предел, срок; строки
`pair.T21`, `T22`, `T23`, `T24` (и закрытие `T05`)."""
from __future__ import annotations

from awgbot.agent.reserve.pair.model import CODE_TRIES, INVITE_S
from awgbot.agent.wire import sas
from awgbot.agent.wire.pair import words

from ._make import Rig, to_connected

WRONG = "000000"                                         # по форме код, совпасть с настоящим не может (2⁻³⁰)


def _progress(rig: Rig, variant: str) -> list:
    return [e for e in rig.events.of("evt_reservePair_invite_progress") if e.variant == variant]


def test_no_invitation_is_gone_and_no_acceptor_yet_is_wait(inviter: Rig):
    """Цена ошибки: код без сопряжения засчитан попыткой (или принят) — у приглашения сгорают попытки до того, как
    принявший вообще подключился."""
    assert inviter.pairing.code_in(WRONG).result == "gone"
    inviter.pairing.issue()
    got = inviter.pairing.code_in(WRONG)
    assert got.result == "wait"
    assert inviter.said_of(words.PairWrong) == [] and inviter.pair_view().state == "waiting"


def test_a_malformed_code_costs_no_attempt(inviter: Rig):
    """Цена ошибки: опечатка в форме съедает одну из трёх попыток — третий раз администратор закрывает приглашение
    сам."""
    to_connected(inviter)
    assert inviter.pairing.code_in("no-code!").result == "format"
    got = inviter.pairing.code_in(WRONG)
    assert (got.result, got.left) == ("wrong", CODE_TRIES - 1), "неформа засчитана попыткой"


def test_a_wrong_code_counts_down_and_tells_the_acceptor(inviter: Rig):
    """Цена ошибки: принявший не узнаёт, что код не подошёл (ждёт молча), или попытки не убывают — код перебирают."""
    invited, _acc = to_connected(inviter)
    got = inviter.pairing.code_in(WRONG)
    inviter.drain()
    assert (got.result, got.left) == ("wrong", CODE_TRIES - 1)
    assert inviter.said_of(words.PairWrong)[-1] == words.PairWrong(left=CODE_TRIES - 1)
    assert inviter.pair_view().state == "connected"
    assert got.invite is not None and got.invite.id == invited.invite.id
    assert not _progress(inviter, "wrong"), "пригласившему отвечает операция; событие о неверном коде — у принявшего"
    assert inviter.fired("T22"), f"не по строке T22: {inviter.rules()}"


def test_the_third_wrong_code_closes_the_invitation(inviter: Rig):
    """Цена ошибки: после третьего неверного кода приглашение живо — код сопряжения перебирают дальше; либо ответ
    не называет закрытое приглашение — его сообщение в чате остаётся с кнопками."""
    invited, _acc = to_connected(inviter)
    got = [inviter.pairing.code_in(WRONG) for _ in range(CODE_TRIES)]
    inviter.drain()
    assert [g.result for g in got] == ["wrong"] * (CODE_TRIES - 1) + ["refused"]
    last = got[-1].invite
    assert last is not None and last.id == invited.invite.id, "ответ не несёт закрытое приглашение"
    assert inviter.pairing.invite() is None and inviter.pairing.live() is False
    assert inviter.pair_view().state == "none"
    assert inviter.said_of(words.PairRefused), "принявшему не сказано, что пары не будет"
    assert "rollback" in inviter.host.ops(), "линк приглашения не снят"
    assert inviter.fired("T23") and inviter.fired("T05"), f"не по строкам T23, T05: {inviter.rules()}"
    assert not _progress(inviter, "refused"), "закрытие своим действием в чате — ответом операции, не событием"


def test_the_right_code_is_case_and_dash_insensitive_and_accepts(inviter: Rig):
    """Цена ошибки: код, продиктованный как показан («K7F-2QX»), не принимается — сопряжение невозможно."""
    _invited, acc = to_connected(inviter)
    got = inviter.pairing.code_in(sas.show(acc.code).lower())
    assert got.result == "ok"
    assert inviter.pair_view().state == "accepted"
    assert inviter.fired("T21"), f"не по строке T21: {inviter.rules()}"


def test_a_code_after_the_hour_is_expired_and_closes(inviter: Rig):
    """Цена ошибки: верный код после срока сопрягает серверы по приглашению, которого уже не должно быть."""
    invited, acc = to_connected(inviter)
    inviter.clock.shift(seconds=INVITE_S + 1)
    got = inviter.pairing.code_in(acc.code)
    inviter.drain()
    assert got.result == "expired"
    assert got.invite is not None and got.invite.id == invited.invite.id, "ответ не несёт закрытое приглашение"
    assert inviter.pairing.live() is False and inviter.pair_view().state == "none"
    assert inviter.fired("T24"), f"не по строке T24: {inviter.rules()}"
