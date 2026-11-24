"""Такт `reserve.invite` (`Pairing.tick`) и события сеанса автомату `pair`: срок приглашения, неподтверждённая пара,
`session:opened/closed/unreachable`; строки `pair.T07`, `T28`, `T29`, `T30`."""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair.model import CONFIRM_S, INVITE_S, Abort

from ._make import Rig, TestInviter, link_inviter, to_acceptor_connected, to_connected


def test_the_hour_runs_out_and_the_tick_drops_the_invitation_once(inviter: Rig):
    """Цена ошибки: линк приглашения живёт дольше часа, или «срок вышел» приходит на каждом такте."""
    invited = inviter.pairing.issue()
    inviter.clock.shift(seconds=INVITE_S - 5)
    inviter.pairing.tick()
    assert inviter.pairing.live() is True, "приглашение закрыто раньше срока"
    inviter.clock.shift(seconds=10)
    inviter.pairing.tick()
    inviter.drain()
    inviter.pairing.tick()
    assert inviter.pairing.invite() is None and inviter.pair_view().state == "none"
    assert "rollback" in inviter.host.ops(), "линк приглашения не снят по сроку"
    expired = [e for e in inviter.events.of("evt_reservePair_invite_progress") if e.variant == "expired"]
    assert len(expired) == 1 and expired[0].fields.get("invite") == invited.invite.id
    assert inviter.fired("T07"), f"не по строке T07: {inviter.rules()}"


def test_the_tick_closes_a_connected_invitation_and_an_acceptor_connection_by_the_token_time(inviter: Rig,
                                                                                             acceptor: Rig):
    """Цена ошибки: сопряжение, начатое до срока, живёт после него у одной из сторон."""
    to_connected(inviter)
    inv = TestInviter(acceptor.clock, expires_in=600)
    to_acceptor_connected(acceptor, inv)
    inviter.clock.shift(seconds=INVITE_S + 1)
    acceptor.clock.shift(seconds=601)
    inviter.pairing.tick()
    acceptor.pairing.tick()
    assert inviter.pairing.live() is False and acceptor.pairing.live() is False


def test_the_tick_without_an_invitation_or_pair_does_nothing(inviter: Rig):
    """Цена ошибки: такт без приглашения что-то снимает (линк, ключи) или пишет переходы раз в минуту."""
    inviter.clock.shift(seconds=INVITE_S + CONFIRM_S)
    inviter.pairing.tick()
    assert inviter.rules() == [] and inviter.host_writes() == []


def test_an_unconfirmed_pair_is_dropped_after_ten_minutes(inviter: Rig):
    """Цена ошибки: пара, у которой первая сессия на новых ключах не встала (вторая сторона не сменила ключи), живёт
    вечно — переезд выбирает пару, до которой не достучаться."""
    invited, _acc = link_inviter(inviter)
    inviter.clock.shift(seconds=CONFIRM_S - 5)
    inviter.pairing.tick()
    assert inviter.pair_view().state == "linked", "пара снята раньше срока подтверждения"
    inviter.clock.shift(seconds=10)
    inviter.pairing.tick()
    inviter.drain()
    assert inviter.pair_view().state == "none" and inviter.store.peer() is None
    unconf = inviter.events.of("evt_reservePair_unconfirmed")
    assert len(unconf) == 1 and unconf[0].fields.get("peer") == "Beta"
    assert unconf[0].fields.get("invite") == invited.invite.id
    assert inviter.fired("T29"), f"не по строке T29: {inviter.rules()}"


def test_a_first_session_confirms_the_pair(inviter: Rig):
    """Цена ошибки: пара с живой сессией снимается через десять минут как неподтверждённая."""
    link_inviter(inviter)
    inviter.engine.send("pair", Event("session:opened"))
    assert inviter.pair_view().confirmed is True
    inviter.clock.shift(seconds=CONFIRM_S + 60)
    inviter.pairing.tick()
    assert inviter.pair_view().state == "linked" and inviter.store.peer() is not None
    assert inviter.events.of("evt_reservePair_unconfirmed") == []
    assert inviter.fired("T28"), f"не по строке T28: {inviter.rules()}"


@pytest.mark.parametrize("where", ["away", "hosting"])
def test_an_unconfirmed_pair_with_moved_users_is_not_dropped(inviter: Rig, where: str):
    """Цена ошибки: снятие неподтверждённой пары идёт, когда пользователи уже у второго сервера (или его — здесь),
    — им некуда вернуться."""
    link_inviter(inviter)
    getattr(inviter, where)()
    inviter.clock.shift(seconds=CONFIRM_S + 1)
    inviter.pairing.tick()
    inviter.drain()
    assert inviter.pair_view().state == "linked" and inviter.store.peer() is not None
    assert inviter.keys.gens() == (1, 1) and "rollback" not in inviter.host.ops()
    assert inviter.events.of("evt_reservePair_unconfirmed") == []


def test_a_kept_unconfirmed_pair_is_named_in_the_log_once(inviter: Rig, caplog):
    """Цена ошибки: такт раз в минуту пишет одну и ту же строку о неснятой паре — журнал засыпан, остальное в нём
    не найти."""
    link_inviter(inviter)
    inviter.away()
    inviter.clock.shift(seconds=CONFIRM_S + 1)
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.reserve"):
        inviter.pairing.tick()
        first = len(caplog.records)
        inviter.pairing.tick()
        inviter.pairing.tick()
    assert first >= 1, "о неснятой неподтверждённой паре в журнале ни слова"
    assert len(caplog.records) == first, "строка о неснятой паре повторяется каждый такт"


def test_the_tick_forgets_the_secrets_of_an_invitation_the_engine_closed(acceptor: Rig):
    """Цена ошибки: приглашение закрыл сам движок (слово автомату, исход снятия линка) — разовый ключ и код
    сопряжения остаются в памяти процесса до следующего сопряжения."""
    to_acceptor_connected(acceptor)
    acceptor.engine.send("pair", Event("word:accept_abort", Abort(why="refused", code="expired")))
    acceptor.drain()
    assert acceptor.pair_view().state == "none" and acceptor.live_memory() is not None, "стенд: закрыто не движком"
    acceptor.pairing.tick()
    assert acceptor.live_memory() is None, "память сопряжения пережила такт после закрытия приглашения"


def test_a_closing_invitation_gives_the_session_nothing_to_pair_with(inviter: Rig, acceptor: Rig):
    """Цена ошибки: сеанс получает ключ сессии сопряжения приглашения, которое уже закрывается, — и открывает по нему
    новую сессию, пока линк снимается."""
    invited = inviter.pairing.issue()
    assert inviter.pairing.pairing_link() is not None
    inviter.pairing.cancel(invited.invite.id)
    assert inviter.pair_view().state == "closing", "стенд: отмена не оставила приглашение закрывающимся"
    assert inviter.pairing.pairing_link() is None
    inv = to_acceptor_connected(acceptor)
    assert acceptor.pairing.pairing_link() is not None
    acceptor.pairing.cancel(inv.pair_id)
    assert acceptor.pair_view().state == "closing", "стенд: отмена не оставила подключение закрывающимся"
    assert acceptor.pairing.pairing_link() is None, "ключ сессии сопряжения отдан при закрывающемся подключении"


def test_a_closed_session_changes_nothing_in_the_pair_or_the_invitation(inviter: Rig):
    """Цена ошибки: разрыв сессии снимает пару или закрывает приглашение — переподключение некуда."""
    to_connected(inviter)
    inviter.engine.send("pair", Event("session:closed"))
    assert inviter.pairing.live() is True and inviter.pair_view().state == "connected"


def test_a_closed_session_keeps_the_pair(inviter: Rig):
    """Цена ошибки: пара снимается на каждом разрыве сессии."""
    link_inviter(inviter)
    inviter.engine.send("pair", Event("session:closed"))
    assert inviter.pair_view().state == "linked" and inviter.store.peer() is not None


def test_unreachable_inviter_is_told_to_the_acceptor_once_per_series(acceptor: Rig):
    """Цена ошибки: принявший ждёт кода от пригласившего, который не отвечает, и не знает об этом (или узнаёт на
    каждой попытке подключения)."""
    acceptor.pairing.accept_go(TestInviter(acceptor.clock).token(), True)
    before = acceptor.pair_events()
    acceptor.engine.send("pair", Event("session:unreachable"))
    after = acceptor.pair_events()
    assert len(after) == len(before) + 1, f"событий о недоступном пригласившем не одно: {after[len(before):]}"
    assert acceptor.pairing.live() is True, "недоступность пригласившего закрыла подключение"


def test_unreachable_is_nothing_to_the_inviter(inviter: Rig):
    """Цена ошибки: пригласившему говорят о недоступности второй стороны, которую он не набирает."""
    inviter.pairing.issue()
    before = inviter.pair_events()
    inviter.engine.send("pair", Event("session:unreachable"))
    assert inviter.pair_events() == before
