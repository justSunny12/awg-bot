"""Автомат `quorum_cand`: края правил точек ключа кворума и окна аварийного кода — слагаемые охран и поля итогов,
которые общие тесты правил не различают."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from awgbot.agent.quorum.model import Confirm, Off, Rel, Tally
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import CODE_WINDOW_S, CandData, CodeWin, InFailed
from tests5.reserve.qcand._make import FACTS, FORM, NODES, NOW, at, ct, fire, got, qt, row, snap, taken, which

NONE = Tally((), (), ())
WATCH = qt("code_link_watch")
EDGE = at(CODE_WINDOW_S)                                   # попытка момента NOW ровно на краю окна счёта
TRIES = (NOW, at(10))                                      # первая к EDGE устарела, вторая ещё в счёте
BY_VOTES = CodeWin(open=True, since=NOW, episode=NOW, by="quorum", told=True)
BY_LINK = CodeWin(open=True, since=NOW, episode=NOW, by="link", told=True)
DOWN: dict[str, Any] = {"active": False, "peer_alive": False, "down_since": NOW}


def win(code: CodeWin, **kw: Any) -> CandData:
    return CandData(peer=FORM, code=code, **kw)


def needed(nxt: Any) -> list[tuple[str, dict[str, Any]]]:
    return [(e.variant, dict(e.fields)) for e in nxt.emits if e.kind == w.CODE_NEEDED]


# ── большинство и причина запроса кода ───────────────────────────────────────
def test_single_voter_no_is_not_a_majority() -> None:
    """Один голосующий большинства не даёт: его «нет» окно не закрывает исходом «голосов хватило» и открытию не
    мешает."""
    alone = Tally((), ("b",), ())
    assert which(row(CandData(peer=FORM)), ct(None, tally=alone), snap(v=1)) == "W20"
    assert which(row(win(BY_VOTES), "code"), ct(None, tally=alone), snap(v=1)) == ""


def test_window_reason_short_for_two_voters() -> None:
    nxt = fire(row(CandData(peer=FORM)), ct(None, tally=NONE), snap(v=2))
    assert [f["reason"] for _, f in needed(nxt)] == ["short", "short"]


def test_window_closed_by_votes_names_quorum_for_two_voters() -> None:
    """Двое голосующих, один видит: окно закрыто исходом «кворум её линии», а не «второй сервер снова видит»."""
    nxt = fire(row(win(BY_VOTES), "code"), ct(None, tally=Tally(("a1",), (), ())), snap(v=2, own="see"))
    assert got(nxt).code.closed == "quorum"


def test_window_kept_while_own_view_is_new_and_nobody_sees() -> None:
    """Свой взгляд ещё не сложился, никто не видит, большинства «нет» нет: окно ждёт взгляда."""
    for own in ("new", "sus"):
        assert which(row(win(BY_VOTES), "code"), ct(None, tally=NONE), snap(own=own)) == ""


# ── повторное открытие и счёт попыток ────────────────────────────────────────
def test_reopen_same_episode_takes_new_cause() -> None:
    was = replace(BY_LINK, open=False, closed="link", closed_at=NOW)
    got_win, _ = w.opened(win(was), FACTS, at(5), by="quorum", since=NOW, n=1, v=3)
    assert got_win.by == "quorum" and got_win.open and got_win.closed is None and got_win.closed_at is None


def test_reopen_same_episode_untold_same_admin_stays_silent() -> None:
    """Первое открытие ушло только своему администратору, а теперь известно, что оба сервера ведёт он же: запрос ему
    не повторяется, и «сказано» не появляется — о закрытии ему тоже не говорится."""
    was = CodeWin(open=False, since=NOW, episode=NOW, by="quorum", told=False, closed="seen", closed_at=NOW)
    got_win, emits = w.opened(win(was), replace(FACTS, same_admin=True), at(5), by="quorum", since=NOW, n=1, v=3)
    assert emits == () and got_win.open and not got_win.told


@pytest.mark.parametrize("since", [NOW, at(7)], ids=["same_episode", "new_episode"])
def test_open_keeps_only_tries_within_the_hour(since: str) -> None:
    was = CodeWin(open=False, since=NOW, episode=NOW, by="quorum", told=True, closed="seen", closed_at=NOW, tries=TRIES)
    got_win, _ = w.opened(win(was), FACTS, EDGE, by="quorum", since=since, n=1, v=3)      # type: ignore[arg-type]
    assert got_win.tries == (at(10),)


def test_close_keeps_only_tries_within_the_hour() -> None:
    got_win, _ = w.closed(win(replace(BY_VOTES, tries=TRIES)), FACTS, EDGE, "seen")
    assert got_win.tries == (at(10),)


def test_code_wrong_counts_only_tries_within_the_hour() -> None:
    """Устаревшая попытка в счёт не идёт: после «код не подошёл» осталось две, а не одна."""
    pending = CodeWin(open=False, since=NOW, episode=NOW, by="quorum", told=True, closed="used", closed_at=at(20),
                      pending=True, tries=(NOW,))
    failed = InFailed(why="open", by="code", fail="code_wrong")                         # type: ignore[arg-type]
    nxt = fire(row(win(pending)), _in_failed(failed), snap(now=EDGE))
    assert got(nxt).code.tries == (EDGE,)
    assert [e.fields["left"] for e in nxt.emits if e.kind == w.CODE_BAD] == [2]
    idle = fire(row(win(pending)), _event("in:idle"), snap(now=EDGE))
    assert got(idle).code.tries == () and got(idle).code.open


def _event(kind: str, body: object = None) -> Any:
    from awgbot.agent.reserve.fsm.table import Event
    return Event(kind, body)


def _in_failed(body: InFailed) -> Any:
    return _event("in:failed", body)


# ── решение в стадии кода без паузы ──────────────────────────────────────────
def test_code_stage_without_pause_is_not_a_paused_decision() -> None:
    """Решение дошло до окна кода своим ходом (точек не набралось): подтверждение машины его заново не пишет, а уход
    большинства «нет» его не снимает правилом паузы — его ведёт машина."""
    d = taken("code", code=BY_VOTES)
    assert which(row(d, "code"), ct(Confirm(NODES, n=8), confirming=True), snap()) == ""
    assert which(row(d, "code"), ct(None, tally=NONE, decided=True), snap()) == ""


def test_rel_leaves_closed_window_alone() -> None:
    """Окно по голосам уже закрыто: снятие решения шагом машины не закрывает его второй раз и не говорит о нём."""
    shut = replace(BY_VOTES, open=False, closed="taken", closed_at=NOW)
    nxt = fire(row(taken("points", code=shut)), ct(Rel(NODES)), snap(now=at(5)))
    assert got(nxt).code == shut and [e for e in nxt.emits if e.kind == w.CODE_SHUT] == []
    assert got(nxt).taking is None


# ── точки: окно кода из стадии точек ─────────────────────────────────────────
def test_points_to_code_counts_episode_from_own_view() -> None:
    from awgbot.agent.reserve.quorum.cand_model import NEED_RETRY_S
    d = taken("points", need_at=NOW, no_since=at(3))
    nxt = fire(row(d), qt(), snap(now=at(2 * NEED_RETRY_S), own_since=at(1)))
    assert got(nxt).code.since == at(1) and got(nxt).code.episode == at(1)
    assert {f["since"] for _, f in needed(nxt)} == {at(1)}
    late = fire(row(d), qt(), snap(now=at(2 * NEED_RETRY_S), own_since=None))
    assert got(late).code.since == at(3)


# ── запасной сигнал по линку ─────────────────────────────────────────────────
def test_link_watch_ignores_closed_link_window() -> None:
    """Закрытое окно помнит, чем было открыто: шаг линка не закрывает его снова и не говорит о закрытии повторно."""
    shut = replace(BY_LINK, open=False, closed="link", closed_at=NOW)
    for facts in ({"own": "see"}, {"own": "uns"}, {"own": "sus"}, {**DOWN, "peer_alive": True, "down_since": None}):
        assert which(row(win(shut)), WATCH, snap(**facts)) == "", facts


@pytest.mark.parametrize("own", ["see", "held", "sus"])
def test_link_window_kept_while_her_quorum_is_off_and_she_is_down(own: str) -> None:
    """Её кворум не решает, а она не на связи: свой взгляд окно по линку не закрывает — его закрывает связь."""
    assert which(row(win(BY_LINK), "code"), WATCH, snap(own=own, **DOWN)) == ""


def test_gateway_view_matters_only_to_a_blind_probe() -> None:
    """«Шлюз её видит» отменяет окно по линку только при слепом своём зонде: при иной причине выключения кворума
    окно открывается и держится."""
    facts = {**DOWN, "off": (Off("keys"),), "gw_sees": True}
    assert which(row(CandData(peer=FORM)), WATCH, snap(now=at(w.up_s(FACTS)), **facts)) == "T32"
    assert which(row(win(BY_LINK), "code"), WATCH, snap(**facts)) == ""
    assert which(row(win(BY_LINK), "code"), WATCH, snap(**{**facts, "blind": True})) == "T33b"
