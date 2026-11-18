"""Машина кандидата (`agent/quorum`, `candidate()`): счёт «нет», опрос, решение «забираю», случай 3, ничья и её
отбой, снятие обязательств.

Цена ошибки: «забираю» без большинства «нет» или раньше T_up — второй писатель при живом лидере; «забираю», не
снятое «вижу» или молчанием, — то же после возврата связи; опрос, не отпущенный `qrel` (`Rel`), держит
обязательства шлюзов до 10 минут; ничья без тревоги — линия молча стоит без переезда; тревога ничьей на каждом
такте — шум со звуком у администраторов.
"""
from __future__ import annotations

import itertools

import pytest

from awgbot.agent.quorum import model as qm
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import T, T0


def _first(events, cls):
    return next((t for t, s in events if isinstance(s, cls)), None)


def _of(events, cls):
    return [(t, s) for t, s in events if isinstance(s, cls)]


def _tie(events, over):
    return [(t, s) for t, s in events if isinstance(s, qm.Tie) and s.over is over]


# ── v = 2 ─────────────────────────────────────────────────────────────────────

def test_v2_two_noes_take_after_t_up_without_asking():
    c = M.candidate(2)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    ev = M.run(c, T0, T0 + 200)
    assert _first(ev, qm.Ask) is None, "опрос без адресатов"
    assert [t for t, _ in _of(ev, qm.Take)] == [T0 + T.up_s]
    assert c.decided()


def test_v2_own_unseen_and_a_silent_gateway_never_take():
    c = M.candidate(2)
    c.set_own("uns", T0)
    assert M.run(c, T0, T0 + 1000, 5) == []
    assert c.idle()


def test_v2_own_see_and_gateway_unseen_is_a_tie_told_once():
    """Чётный ансамбль: v = 2, кандидат видит, шлюз нет — ничья: переезда нет, тревога через T_tie, одна."""
    c = M.candidate(2)
    c.set_own("see", T0)
    c.view_in("a1", "uns", T0)
    ev = M.run(c, T0, T0 + 1000, 5)
    assert not _of(ev, qm.Take)
    assert [t for t, _ in _tie(ev, False)] == [T0 + T.tie_s]
    assert c.is_tie()


# ── v = 3, 4 ─────────────────────────────────────────────────────────────────

def test_v3_own_and_one_gateway_ask_the_other_and_repeat_with_jitter():
    c = M.candidate(3)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    ev = M.run(c, T0, T0 + 45)
    asks = _of(ev, qm.Ask)
    assert asks and asks[0] == (T0, qm.Ask(("a2",))) and all(s == qm.Ask(("a2",)) for _, s in asks)
    assert 2 <= len(asks) <= 3
    assert T0 + 0.6 * T.ask_repeat_s <= asks[1][0] <= T0 + 1.4 * T.ask_repeat_s, "повтор опроса не в окне ± 40 %"
    c.view_in("a2", "uns", T0 + 50)
    ev = M.run(c, T0 + 46, T0 + 200)
    assert _first(ev, qm.Ask) is None, "опрос тому, кто уже сказал «нет»"
    assert [t for t, _ in _of(ev, qm.Take)] == [T0 + T.up_s], "третий голос сдвинул момент решения"


@pytest.mark.parametrize("pick,factor", [(lambda lo, hi: lo, 0.6), (lambda lo, hi: hi, 1.4),
                                         (lambda lo, hi: (lo + hi) / 2, 1.0)])
def test_the_ask_repeat_comes_from_the_spread_function_of_the_caller(pick, factor):
    """Случайность — у вызывающего: машина спрашивает разброс в пределах ± 40 % и повторяет опрос через
    `ask_repeat_s` на названный множитель."""
    asked: list[tuple[float, float]] = []

    def spread(lo, hi):
        asked.append((lo, hi))
        return pick(lo, hi)
    c = M.candidate(3, spread)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    ev = M.run(c, T0, T0 + 60, 0.5)
    asks = [t for t, _ in _of(ev, qm.Ask)]
    assert asks[:2] == [T0, T0 + T.ask_repeat_s * factor], asks
    assert asked and all(lo == pytest.approx(0.6) and hi == pytest.approx(1.4) for lo, hi in asked)


def test_v3_own_unseen_without_gateway_no_does_nothing():
    c = M.candidate(3)
    c.set_own("uns", T0)
    c.view_in("a1", "see", T0)
    c.view_in("a2", "see", T0)
    assert M.run(c, T0, T0 + 1000, 5) == []


def test_v4_two_noes_ask_both_and_the_third_starts_t_up():
    c = M.candidate(4)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    c.view_in("a2", "see", T0)
    c.view_in("a3", "see", T0)
    assert c.tick(T0) == (qm.Ask(("a2", "a3")),)
    assert c.take_deadline() is None
    c.view_in("a2", "uns", T0 + 15)
    ev = M.run(c, T0 + 15, T0 + 200)
    assert _first(ev, qm.Take) == T0 + 15 + T.up_s


def test_a_see_that_drops_the_majority_releases_and_restarts():
    c = M.candidate(3)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    assert c.tick(T0) == (qm.Ask(("a2",)),)
    c.view_in("a1", "see", T0 + 60)
    assert qm.Rel() in c.tick(T0 + 60)
    assert c.take_deadline() is None
    c.view_in("a1", "uns", T0 + 70)
    ev = M.run(c, T0 + 70, T0 + 250)
    assert [t for t, _ in _of(ev, qm.Take)] == [T0 + 70 + T.up_s]


def test_a_dead_channel_drops_the_no_like_silence():
    c = M.candidate(3)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    c.tick(T0)
    c.channel("a1", False)
    assert qm.Rel() in c.tick(T0 + 10)
    assert not _of(M.run(c, T0 + 11, T0 + 300, 5), qm.Take)
    c.channel("a1", True)
    assert _first(M.run(c, T0 + 301, T0 + 500), qm.Take) == T0 + 301 + T.up_s


def test_a_drop_without_a_prior_ask_still_releases():
    c = M.candidate(2)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    c.tick(T0)
    c.view_in("a1", "see", T0 + 10)
    assert c.tick(T0 + 10) == (qm.Rel(),)


def test_take_is_given_once():
    c = M.candidate(2)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    assert len(_of(M.run(c, T0, T0 + 1000, 5), qm.Take)) == 1


def test_blocked_releases_and_does_not_take_at_once():
    c = M.candidate(3)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    assert _first(M.run(c, T0, T0 + T.up_s), qm.Take) == T0 + T.up_s
    assert c.blocked() == (qm.Rel(),)
    assert c.take_deadline() is None
    assert not _of(M.run(c, T0 + T.up_s + 1, T0 + 2 * T.up_s), qm.Take)


def test_reset_starts_the_count_anew():
    c = M.candidate(2)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    M.run(c, T0, T0 + T.up_s)
    c.reset()
    assert c.idle() and not c.decided() and c.take_deadline() is None


# ── случай 3 ─────────────────────────────────────────────────────────────────

def test_case_three_takes_after_rf_block_without_asking():
    c = M.candidate(3)
    c.set_own("see", T0)
    c.view_in("a1", "uns", T0)
    c.view_in("a2", "uns", T0)
    ev = M.run(c, T0, T0 + 1000, 5)
    assert _first(ev, qm.Ask) is None
    assert [t for t, _ in _of(ev, qm.Take)] == [T0 + T.rf_block_s]


@pytest.mark.parametrize("tb_off,want_off", [(300, 400), (850, 900), (10, 110)])
def test_case_three_with_own_unseen_later_takes_at_the_earlier_deadline(tb_off, want_off):
    c = M.candidate(3)
    c.set_own("see", T0)
    c.view_in("a1", "uns", T0)
    c.view_in("a2", "uns", T0)
    M.run(c, T0, T0 + tb_off - 5, 5)
    c.set_own("uns", T0 + tb_off)
    ev = M.run(c, T0 + tb_off, T0 + 1000, 5)
    assert [t for t, _ in _of(ev, qm.Take)] == [T0 + want_off]


# ── ничья ────────────────────────────────────────────────────────────────────

def _tie4():
    c = M.candidate(4)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    c.view_in("a2", "see", T0)
    c.view_in("a3", "see", T0)
    return c


def test_v4_two_against_two_is_a_tie_told_once():
    ev = M.run(_tie4(), T0, T0 + 1000, 5)
    assert [t for t, _ in _tie(ev, False)] == [T0 + T.tie_s]
    assert not _of(ev, qm.Take) and not _tie(ev, True)


def test_a_silent_voter_breaks_the_tie():
    c = _tie4()
    c.channel("a3", False)
    assert not _tie(M.run(c, T0, T0 + 1000, 5), False), "ничья с молчащим голосующим"


def test_a_voter_that_never_spoke_is_silent_and_there_is_no_tie():
    c = M.candidate(4)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    c.view_in("a2", "see", T0)
    assert not _tie(M.run(c, T0, T0 + 1000, 5), False)


def test_tie_over_after_the_clear_time_without_the_tie():
    c = _tie4()
    M.run(c, T0, T0 + T.tie_s, 5)
    c.view_in("a3", "uns", T0 + 200)
    ev = M.run(c, T0 + 200, T0 + 400, 5)
    assert [t for t, _ in _tie(ev, True)] == [T0 + 200 + T.tie_clear_s]
    assert not _tie(ev, False)


def test_a_tie_back_within_the_clear_time_is_the_same_episode():
    c = _tie4()
    M.run(c, T0, T0 + T.tie_s, 5)
    c.view_in("a3", "uns", T0 + 200)
    M.run(c, T0 + 200, T0 + 230, 5)
    c.view_in("a3", "see", T0 + 235)
    ev = M.run(c, T0 + 235, T0 + 1000, 5)
    assert not _tie(ev, False) and not _tie(ev, True), f"дребезг ничьей: {ev}"


def test_no_tie_over_when_no_tie_was_told():
    c = _tie4()
    M.run(c, T0, T0 + 100, 5)
    c.view_in("a3", "uns", T0 + 105)
    assert not _tie(M.run(c, T0 + 105, T0 + 400, 5), True)


# ── таблица истинности ───────────────────────────────────────────────────────

VIEWS = ("see", "sus", "uns", "held", None)


@pytest.mark.parametrize("v", [2, 3, 4, 5, 6])
def test_truth_table_of_the_candidate(v):
    """Ансамбли 3–7 узлов: «забираю» через T_up — только при своём `uns` и «нет» > v/2; при своём «вижу» и «нет»
    шлюзов > v/2 — через T_up_rf; иначе — никогда."""
    views = VIEWS if v <= 4 else ("see", "uns", None)
    for combo in itertools.product(views, repeat=v):
        c = M.candidate(v)
        own, rest = combo[0], combo[1:]
        if own is not None:
            c.set_own(own, T0)
        for i, w in enumerate(rest, 1):
            if w is not None:
                c.view_in(f"a{i}", w, T0)
        no = sum(1 for w in combo if w == "uns")
        take = _first(M.run(c, T0, T0 + T.rf_block_s + 10, 5), qm.Take)
        if own == "uns" and qm.majority(no, v):
            want = T0 + T.up_s
        elif own != "uns" and qm.majority(no, v):
            want = T0 + T.rf_block_s
        else:
            want = None
        assert take == want, f"v={v} {combo}: «забираю» в {take}, ожидалось {want}"


@pytest.mark.parametrize("v", [2, 3, 4, 5])
def test_adding_a_no_never_turns_a_take_into_no_take(v):
    """Монотонность: ещё один «нет» вместо «вижу» не отменяет «забираю» и не отодвигает его."""
    views = ("see", "uns")
    for combo in itertools.product(views, repeat=v - 1):
        def take_at(gw_views):
            c = M.candidate(v)
            c.set_own("uns", T0)
            for i, w in enumerate(gw_views, 1):
                c.view_in(f"a{i}", w, T0)
            return _first(M.run(c, T0, T0 + T.rf_block_s + 10, 5), qm.Take)
        base = take_at(combo)
        for k, w in enumerate(combo):
            if w == "see":
                more = take_at(combo[:k] + ("uns",) + combo[k + 1:])
                if base is not None:
                    assert more is not None and more <= base, (v, combo, k)


@pytest.mark.parametrize("v", [3, 4, 5])
def test_decision_is_symmetric_under_permutation_of_gateways(v):
    """Решение не зависит от того, какой именно шлюз сказал «нет»: перестановка взглядов шлюзов — тот же исход."""
    for combo in itertools.product(("see", "uns", None), repeat=v - 1):
        outcomes = set()
        for perm in set(itertools.permutations(combo)):
            c = M.candidate(v)
            c.set_own("uns", T0)
            for i, w in enumerate(perm, 1):
                if w is not None:
                    c.view_in(f"a{i}", w, T0)
            outcomes.add(_first(M.run(c, T0, T0 + T.up_s + 10, 5), qm.Take))
        assert len(outcomes) == 1, (v, combo, outcomes)


# ── обязательства снова видящих ──────────────────────────────────────────────

def _said_no_and_sees_again(v=3):
    c = M.candidate(v)
    c.set_own("see", T0)
    c.view_in("a1", "uns", T0)
    assert c.tick(T0) == () and c.idle()
    c.view_in("a1", "see", T0 + 5)
    c.tick(T0 + 5)
    return c


def test_a_lone_no_seen_again_is_named_once():
    c = _said_no_and_sees_again()
    assert c.seen_again() == ("a1",)
    c.unpledge(("a1",))
    assert c.seen_again() == (), "снятое обязательство названо снова"


def test_seen_again_needs_a_live_channel():
    c = M.candidate(3)
    c.set_own("see", T0)
    c.view_in("a1", "uns", T0)
    c.tick(T0)
    c.view_in("a1", "see", T0 + 5)
    c.channel("a1", False)
    assert c.seen_again() == ()


def test_seen_again_is_empty_while_counting():
    c = M.candidate(2)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    c.tick(T0)
    assert not c.idle() and c.seen_again() == ()


def test_pledged_names_those_who_said_no():
    c = M.candidate(3)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    c.tick(T0)
    assert "a1" in c.pledged()


def test_infos_keep_the_reported_probe_info():
    from awgbot.agent.wire.quorum.probe import ProbeInfo
    c = M.candidate(3)
    info = ProbeInfo(hs=2, flow=False, at="2026-11-19T12:00:00+03:00")
    c.view_in("a1", "uns", T0, since="2026-11-19T11:59:00+03:00", e=12, info=info)
    assert c.infos()["a1"] == info


def test_tally_shows_yes_no_silent():
    c = _tie4()
    t = c.tally()
    assert set(t.no) == {"b", "a1"} and set(t.yes) == {"a2", "a3"} and t.silent == ()
