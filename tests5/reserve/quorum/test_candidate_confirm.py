"""Машина кандидата (`agent/quorum`, `candidate()`): подтверждение «забираю», совместный счёт по двум ансамблям,
отметка удержания, ничья, ближайший срок и чтения.

Цена ошибки: решение без подтверждения большинства или по подтверждению снятого решения — шлюз, уже снова
говорящий лидеру «да», в счёте «забираю»: два писателя одной линии; подтверждение раньше срока после своей отметки
удержания — лидер, которого отметка держит с правом записи, ещё не огорожен; решение, пережившее распад большинства,
— приём при видящих лидера шлюзах; счёт по одному ансамблю при смене состава — кандидат и лидер с большинством по
разным составам; срок, который машина не назвала, — шаг ждёт запасного такта; срок, названный зря, — холостые
побудки без конца.
"""
from __future__ import annotations

import pytest

from awgbot.agent.quorum import api
from awgbot.agent.quorum import model as qm
from awgbot.agent.wire.quorum.probe import ProbeInfo
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import G, T, T0

V, UP, HOLD, CONF = T.vote_s, T.up_s, T.hold_s, T.confirm_s
BOTH = ("a1", "a2")


def _of(ev, kind):
    return [(t, s) for t, s in ev if isinstance(s, kind)]


def _uns(v=3):
    return {n: "uns" for n in M.voters(v)[1:]}


def _confirming(v=3, own="uns", says=None):
    """Условие решения созрело в T0 + up_s: «нет» шлюзов — с T0, своё — тоже с T0 (либо свой взгляд — «вижу»);
    первый `Confirm` выдан внеочередным кругом и ещё без ответов."""
    c = M.candidate(v)
    if own == "uns":
        c.set_own("uns", T0)
    else:
        c.view_in("a1", "uns", T0)
    ev = M.run(c, T0, T0 + UP, says or _uns(v))
    (at, step), = _of(ev, qm.Confirm)
    assert at == T0 + UP and c.confirming() and not c.decided(), "подготовка: подтверждение не начато"
    return c, step


# ── подтверждение ────────────────────────────────────────────────────────────
def test_confirm_goes_to_every_gateway_with_a_ripe_window_and_not_to_the_own_node():
    _, step = _confirming(4)
    assert step.nodes == ("a1", "a2", "a3")


def test_a_gateway_with_a_young_window_is_not_asked_to_confirm():
    _, step = _confirming(4, says={"a1": "uns", "a2": "uns", "a3": lambda t: "uns" if t >= T0 + 20 else "see"})
    assert step.nodes == BOTH


def test_the_own_vote_alone_decides_nothing_and_wakes_nobody():
    c = M.candidate(1)
    c.set_own("uns", T0)
    assert c.deadline(T0) is None and M.run(c, T0, T0 + 1000) == []
    assert c.no_since(T0 + 1000) == T0 and not c.confirming()


def test_no_confirm_sooner_than_the_hold_time_after_the_last_own_hold_mark():
    c = M.candidate(3)
    c.set_own("uns", T0)
    c.held_sent(T0 + 20)
    c.held_sent(T0 + 30)
    assert _of(M.run(c, T0 + 30, T0 + 200, _uns()), qm.Confirm)[0][0] == T0 + 30 + HOLD


def test_no_confirm_sooner_than_the_hold_time_after_the_machine_was_made():
    c = M.candidate(3, now=T0 - 5)
    c.set_own("uns", T0)
    assert _of(M.run(c, T0, T0 + 200, _uns()), qm.Confirm)[0][0] == T0 - 5 + HOLD


def test_confirm_is_repeated_with_every_round_to_those_who_have_not_answered():
    c, first = _confirming(own="see")
    c.take_ok("a1", first.n, T0 + UP + 1)
    ev = M.run(c, T0 + UP + 1, T0 + UP + 9, _uns())
    assert _of(ev, qm.Confirm) == [(T0 + UP + 4, qm.Confirm(("a2",), first.n + 1)),
                                   (T0 + UP + 8, qm.Confirm(("a2",), first.n + 2))]
    assert not _of(ev, qm.Take)


def test_take_when_the_confirmed_with_the_own_ripe_vote_are_a_majority():
    c, first = _confirming()
    c.take_ok("a1", first.n, T0 + UP + 1)
    assert c.deadline(T0 + UP + 1) <= T0 + UP + 1
    assert c.tick(T0 + UP + 1) == (qm.Take(("a1",)),)
    assert c.decided() and not c.confirming()
    c.take_ok("a2", first.n, T0 + UP + 2)
    assert c.tick(T0 + UP + 2) == (), "решение принимается один раз"


def test_the_own_seeing_view_is_not_a_vote_and_both_gateways_must_confirm():
    c, first = _confirming(own="see")
    c.take_ok("a1", first.n, T0 + UP + 1)
    assert c.tick(T0 + UP + 1) == ()
    c.take_ok("a2", first.n, T0 + UP + 2)
    assert c.tick(T0 + UP + 2) == (qm.Take(BOTH),)


def test_the_own_vote_counts_from_the_moment_its_window_ripens():
    c = M.candidate(3)
    c.view_in("a1", "uns", T0)
    M.run(c, T0, T0 + 5, _uns())
    c.set_own("uns", T0 + 5)
    (_, first), = _of(M.run(c, T0 + 5, T0 + UP, _uns()), qm.Confirm)
    c.take_ok("a1", first.n, T0 + UP + 1)
    assert c.tick(T0 + UP + 1) == (), "своё окно ещё не вышло"
    assert _of(M.run(c, T0 + UP + 1, T0 + UP + 5, _uns()), qm.Take) == [(T0 + 5 + UP, qm.Take(("a1",)))]


def test_release_exactly_after_the_confirm_time_and_a_new_decision_only_with_the_next_round():
    c, first = _confirming()
    ev = M.run(c, T0 + UP, T0 + UP + CONF + 3, _uns())
    assert [s for t, s in ev if t == T0 + UP + CONF] == [qm.Rel(BOTH)], "новое решение — не внеочередным кругом"
    assert _of(ev, qm.Rel) == [(T0 + UP + CONF, qm.Rel(BOTH))]
    assert [s for t, s in ev if t == T0 + UP + 12] == [qm.Ask(BOTH, first.n + 3), qm.Confirm(BOTH, first.n + 3)]


@pytest.mark.parametrize("why", ["seen", "lapsed"])
def test_a_refusal_that_drops_the_majority_releases_and_the_window_of_the_node_starts_anew(why):
    c, first = _confirming(own="see")
    c.take_no("a1", first.n, why, T0 + UP + 1)
    assert c.no_since(T0 + UP + 1) is None
    assert c.tick(T0 + UP + 1) == (qm.Rel(BOTH),)


@pytest.mark.parametrize("why, anew", [("seen", True), ("lapsed", True), ("epoch", False)])
def test_the_window_of_a_refusing_node_starts_anew_unless_it_refused_by_epoch(why, anew):
    c, first = _confirming()
    c.take_no("a1", first.n, why, T0 + UP + 1)
    assert c.tick(T0 + UP + 1) == (), "своего голоса и второго шлюза на большинство хватает"
    M.run(c, T0 + UP + 1, T0 + UP + 4, _uns())                  # отказавший снова отвечает «нет» — круг в T0 + 59
    c.channel("a2", False, T0 + UP + 5)                         # большинство теперь замыкает отказавший
    assert c.no_since(T0 + UP + 5) == (T0 + UP + 4 if anew else T0)


def test_a_refusal_by_epoch_releases_but_keeps_the_vote_and_the_window():
    c, first = _confirming(own="see")
    c.take_no("a1", first.n, "epoch", T0 + UP + 1)
    assert c.no_since(T0 + UP + 1) == T0
    assert c.tick(T0 + UP + 1) == (qm.Rel(BOTH),), "подтвердить большинством уже некому"
    ev = M.run(c, T0 + UP + 1, T0 + UP + 5, _uns())
    assert _of(ev, qm.Confirm) == [(T0 + UP + 4, qm.Confirm(BOTH, first.n + 1))]


def test_a_refusal_that_leaves_a_majority_possible_does_not_release():
    c, first = _confirming()
    c.take_no("a1", first.n, "epoch", T0 + UP + 1)
    assert c.tick(T0 + UP + 1) == ()
    c.take_ok("a1", first.n, T0 + UP + 2)                        # выбывший из N обратно не входит
    assert c.tick(T0 + UP + 2) == ()
    c.take_ok("a2", first.n, T0 + UP + 3)
    assert c.tick(T0 + UP + 3) == (qm.Take(("a2",)),)


def test_a_late_confirmation_of_a_released_decision_is_not_counted():
    c, first = _confirming(own="see")
    second = _of(M.run(c, T0 + UP, T0 + UP + 12, _uns()), qm.Confirm)[-1][1]
    assert second.n == first.n + 3 and c.confirming(), "подготовка: второе решение не начато"
    c.take_ok("a1", first.n, T0 + UP + 13)
    c.take_ok("a1", first.n + 2, T0 + UP + 13)
    c.take_ok("a2", second.n, T0 + UP + 13)
    assert c.tick(T0 + UP + 13) == ()
    c.take_ok("a1", second.n, T0 + UP + 14)
    (take,) = c.tick(T0 + UP + 14)
    assert isinstance(take, qm.Take) and sorted(take.nodes) == list(BOTH)


def test_an_answer_outside_a_decision_or_not_to_its_confirm_changes_nothing():
    c = M.candidate(3)
    c.set_own("uns", T0)
    c.take_ok("a1", 1, T0)
    c.take_no("a2", 1, "seen", T0)
    ev = M.run(c, T0, T0 + UP, _uns())
    (_, first), = _of(ev, qm.Confirm)
    assert first.nodes == BOTH and not _of(ev, qm.Take) and not _of(ev, qm.Rel)
    c.take_ok("a9", first.n, T0 + UP + 1)
    c.take_ok("a1", first.n + 100, T0 + UP + 1)
    c.take_no("a2", first.n - 1, "seen", T0 + UP + 1)
    assert c.tick(T0 + UP + 1) == () and c.no_since(T0 + UP + 1) == T0
    assert c.tally(T0 + UP + 1).no == ("b",) + BOTH, "отказ с чужим номером снял голос узла"


def test_drop_gives_no_release_and_the_next_decision_comes_with_the_next_round():
    c, first = _confirming()
    c.drop(T0 + UP + 1)
    assert not c.confirming() and c.tick(T0 + UP + 1) == ()
    ev = M.run(c, T0 + UP + 1, T0 + UP + 4, _uns())
    assert [s for _, s in ev] == [qm.Ask(BOTH, first.n + 1), qm.Confirm(BOTH, first.n + 1)]
    c.take_ok("a1", first.n, T0 + UP + 5)
    assert c.tick(T0 + UP + 5) == (), "подтверждение брошенного решения засчитано новому"


def test_after_take_the_decision_lives_on_renewed_votes_and_is_released_when_they_fall_apart():
    c, first = _confirming()
    c.take_ok("a1", first.n, T0 + UP + 1)
    assert c.tick(T0 + UP + 1) == (qm.Take(("a1",)),)
    ev = M.run(c, T0 + UP + 1, T0 + UP + 101, _uns())
    assert [type(s) for _, s in ev] == [qm.Ask] * 25 and c.decided(), "круги быстрые, голоса не истекают"
    ev = M.run(c, T0 + UP + 101, T0 + UP + 110, {"a1": "see", "a2": "see"})
    assert _of(ev, qm.Rel) == [(T0 + UP + 104, qm.Rel(BOTH))], "снятие — всем, кому шло подтверждение"
    assert not c.decided() and not c.confirming()


def test_without_new_answers_the_votes_expire_the_decision_is_released_and_never_taken():
    c, _ = _confirming()
    ev = M.run(c, T0 + UP, T0 + 300)
    assert [t - T0 for t, _ in _of(ev, qm.Rel)] == [UP + CONF, UP + V], "срок подтверждения, затем истечение голосов"
    assert not _of(ev, qm.Take) and c.no_since(T0 + 300) is None
    assert max(t for t, _ in _of(ev, qm.Confirm)) < T0 + UP + V


def test_reset_starts_the_votes_the_windows_and_the_decision_anew():
    c, first = _confirming()
    c.reset(T0 + UP + 1)
    assert not c.confirming() and c.no_since(T0 + UP + 1) is None and c.episode()
    c.view_in("a1", "uns", T0 + UP + 1, n=first.n)
    assert c.tally(T0 + UP + 1).no == ("b",), "ответ на круг, выданный до сброса, принят голосом"
    ev = M.run(c, T0 + UP + 1, T0 + UP + 1 + UP, _uns())
    assert ev[0] == (T0 + UP + 1, qm.Ask(BOTH, first.n + 1)), "каналы и счётчик кругов остаются, круг — сразу"
    assert not _of(ev, qm.Rel), "сброс шага снятия не даёт"
    assert [t for t, _ in _of(ev, qm.Confirm)] == [T0 + UP + 1 + UP], "окна — от сброса"


# ── совместный счёт ──────────────────────────────────────────────────────────
def _joint(active, proposed):
    c = api.candidate("a", "b", T, M.one, 0.0)
    c.set_members(M.ens(active), M.ens(proposed, G + 1), 0.0)
    for n in sorted(set(active + proposed) - {"b"}):
        c.channel(n, True, 0.0)
    c.set_own("uns", T0)
    return c


def test_the_condition_must_hold_in_each_ensemble_apart():
    says = {"a1": "uns", "a2": "uns", "a3": "see", "a4": "see", "a5": "see"}
    c = _joint(("b", "a1", "a2"), ("b", "a3", "a4", "a5"))
    ev = M.run(c, T0, T0 + 300, says)
    assert ev[0][1].nodes == ("a1", "a2", "a3", "a4", "a5"), "круг: действующий ансамбль, затем предложенный"
    assert not _of(ev, qm.Confirm), "большинство только в действующем ансамбле"
    alone = M.candidate(3)
    alone.set_own("uns", T0)
    assert _of(M.run(alone, T0, T0 + 300, says), qm.Confirm)[0][0] == T0 + UP


def test_a_node_in_both_ensembles_counts_in_both():
    c = _joint(("b", "a1", "a2"), ("b", "a3", "a1"))
    ev = M.run(c, T0, T0 + UP, {"a1": "uns", "a2": "see", "a3": "see"})
    (at, first), = _of(ev, qm.Confirm)
    assert at == T0 + UP and first.nodes == ("a1",)
    c.take_ok("a1", first.n, T0 + UP + 1)
    assert c.tick(T0 + UP + 1) == (qm.Take(("a1",)),)


def test_new_ensembles_do_not_release_a_running_decision_but_the_next_tick_checks_them():
    c, _ = _confirming()
    c.set_members(M.ens(M.voters(7), G + 1), None, T0 + UP + 1)
    assert c.confirming()
    assert c.tick(T0 + UP + 1) == (qm.Rel(BOTH),), "три «нет» из семи — не большинство"


def test_a_node_outside_both_ensembles_loses_its_vote_its_window_and_its_place_in_the_decision():
    c, first = _confirming()
    c.set_members(M.ens(("b", "a1", "a3"), G + 1), None, T0 + UP + 1)
    assert c.confirming() and c.tick(T0 + UP + 1) == ()
    c.take_ok("a2", first.n, T0 + UP + 2)
    assert c.tick(T0 + UP + 2) == ()
    c.take_ok("a1", first.n, T0 + UP + 3)
    assert c.tick(T0 + UP + 3) == (qm.Take(("a1",)),)
    c.set_members(M.ens(M.voters(3), G + 2), None, T0 + UP + 4)
    assert c.tally(T0 + UP + 4) == qm.Tally(yes=(), no=("b", "a1"), silent=("a2",)), "голос ушедшего узла вернулся"


# ── удержание ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("own, unseen, want", [
    ("see", 0, True), ("see", 1, True), ("see", 2, False), ("held", 0, True), ("held", 1, True), ("held", 2, False),
    ("uns", 0, False), ("uns", 2, False), ("sus", 0, False), ("new", 0, False)])
def test_holding_needs_the_own_seeing_view_and_no_majority_of_good_noes(own, unseen, want):
    c = M.candidate(3, own=own)
    for n in BOTH[:unseen]:
        c.view_in(n, "uns", T0)
    M.run(c, T0, T0 + 10, {"a1": "see", "a2": "see", **{n: "uns" for n in BOTH[:unseen]}})
    assert c.holding(T0 + 10) is want


def test_no_holding_while_a_decision_runs():
    c, _ = _confirming(own="see")
    c.channel("a1", False, T0 + UP + 1)
    assert not c.holding(T0 + UP + 1), "большинства уже нет, но решение ещё не снято"
    assert c.tick(T0 + UP + 1) == (qm.Rel(BOTH),)
    assert c.holding(T0 + UP + 1)


# ── ничья ────────────────────────────────────────────────────────────────────
def _tie(ev, over=False):
    return [t - T0 for t, s in ev if s == qm.Tie(over=over)]


def _two():
    """v = 2: кандидат видит лидера, шлюз говорит «нет» — эпизод открыт его словом в T0."""
    c = M.candidate(2)
    c.view_in("a1", "uns", T0)
    return c


def _four():
    c = M.candidate(4)
    c.view_in("a2", "uns", T0)
    return c


def test_v2_own_seeing_and_the_gateway_not_is_a_tie_told_once_after_the_tie_time():
    c = _two()
    ev = M.run(c, T0, T0 + 1000, {"a1": "uns"}, lag=0.5)
    assert _tie(ev) == [0.5 + T.tie_s], "срок — от ответа, сложившего ничью"
    assert not _tie(ev, True) and not _of(ev, qm.Confirm) and c.is_tie(T0 + 1000)
    assert [t - T0 for t, _ in _of(ev, qm.Ask)][:4] == [0, 30, 60, 90], "при ничьей решение невозможно — круги редкие"


def test_v4_two_against_two_is_a_tie_told_once():
    ev = M.run(_four(), T0, T0 + 1000, {"a1": "see", "a2": "uns", "a3": "uns"}, lag=0.5)
    assert _tie(ev) == [0.5 + T.tie_s] and not _tie(ev, True) and not _of(ev, qm.Confirm)


@pytest.mark.parametrize("says", [{"a1": "see", "a2": "uns"}, {"a1": "sus", "a2": "uns", "a3": "uns"},
                                  {"a1": "new", "a2": "uns", "a3": "uns"}])
def test_a_silent_or_an_undecided_node_makes_no_tie(says):
    c = _four()
    assert not _tie(M.run(c, T0, T0 + 1000, says, lag=0.5)) and not c.is_tie(T0 + 1000)


def test_one_lost_slow_round_does_not_call_off_a_told_tie():
    ev = M.run(_two(), T0, T0 + 600, {"a1": lambda t: None if t == T0 + 120 else "uns"}, lag=0.5)
    assert _tie(ev) == [0.5 + T.tie_s] and not _tie(ev, True)


def test_the_tie_is_called_off_after_the_clear_time_without_it():
    ev = M.run(_two(), T0, T0 + 600, {"a1": lambda t: "uns" if t < T0 + 120 else "see"}, lag=0.5)
    assert _tie(ev) == [0.5 + T.tie_s] and _tie(ev, True) == [120.5 + T.tie_clear_s]


def test_a_tie_back_within_the_clear_time_is_the_same_announcement():
    c = _two()
    ev = M.run(c, T0, T0 + 130, {"a1": lambda t: "uns" if t < T0 + 120 else "see"}, lag=0.5)
    assert not c.is_tie(T0 + 130)
    c.view_in("a1", "uns", T0 + 150)
    ev += M.run(c, T0 + 150, T0 + 600, {"a1": "uns"}, lag=0.5)
    assert _tie(ev) == [0.5 + T.tie_s] and not _tie(ev, True) and c.is_tie(T0 + 600)


def test_tie_since_is_the_input_that_made_the_tie_and_none_without_a_tie():
    c = _two()
    assert c.tie_since(T0) is None, "ответа на круг ещё нет — ничьей нет"
    M.run(c, T0, T0 + 50, {"a1": "uns"}, lag=0.5)
    assert c.is_tie(T0 + 50) and c.tie_since(T0 + 50) == T0 + 0.5, "до объявления — тот же момент"
    M.run(c, T0 + 50, T0 + 119, {"a1": "uns"}, lag=0.5)
    assert c.tie_since(T0 + 119) == T0 + 0.5, "объявление момент не сдвигает"
    c.view_in("a1", "see", T0 + 120)
    assert c.tie_since(T0 + 120) is None and not c.is_tie(T0 + 120)
    c.view_in("a1", "uns", T0 + 150)
    assert c.tie_since(T0 + 150) is None, "слово по смене взгляда — не голос: ничью сложит ответ на круг"
    M.run(c, T0 + 150, T0 + 170, {"a1": "uns"}, lag=0.5)
    back = c.tie_since(T0 + 170)
    assert c.is_tie(T0 + 170) and back is not None and T0 + 150 < back <= T0 + 170, "вернулась — момент возврата"
    c.reset(T0 + 175)
    assert c.tie_since(T0 + 175) is None


def test_a_tie_that_was_not_told_is_not_called_off():
    ev = M.run(_two(), T0, T0 + 1000, {"a1": lambda t: "uns" if t < T0 + 60 else "see"}, lag=0.5)
    assert not _tie(ev) and not _tie(ev, True)


def test_reset_breaks_the_tie_but_does_not_take_back_the_announcement():
    gone, back = _two(), _two()
    for c in (gone, back):
        assert _tie(M.run(c, T0, T0 + 100, {"a1": "uns"}, lag=0.5)) == [0.5 + T.tie_s]
        c.reset(T0 + 100)
        assert not c.is_tie(T0 + 100)
    assert _tie(M.run(gone, T0 + 100, T0 + 600), True) == [100 + T.tie_clear_s]
    back.view_in("a1", "uns", T0 + 110)
    ev = M.run(back, T0 + 110, T0 + 600, {"a1": "uns"}, lag=0.5)
    assert not _tie(ev) and not _tie(ev, True), "ничья вернулась в срок отбоя — объявление то же"


# ── чтения ───────────────────────────────────────────────────────────────────
def test_tally_goes_by_the_last_accepted_answers_of_the_gateways_that_are_not_silent():
    c = M.candidate(5)
    c.set_own("uns", T0 - 5)
    n = c.tick(T0)[0].n
    for node, w in (("a1", "see"), ("a2", "uns"), ("a3", "sus")):
        c.view_in(node, w, T0 + 1, n=n)
    want = qm.Tally(yes=("a1",), no=("b", "a2"), silent=("a3", "a4"))
    assert c.tally(T0 + 1) == want
    assert c.tally(T0 + V + 1) == want and c.no_since(T0 + V + 1) is None, "слово для показа живёт и после срока голоса"
    c.set_own("held", T0 + 20)
    assert c.tally(T0 + 20).yes == ("b", "a1")
    c.set_own("uns", T0 + 21)
    assert [type(s) for s in c.tick(T0 + 21)] == [qm.Ask]
    assert c.tally(T0 + 21 + V) == qm.Tally(yes=(), no=("b",), silent=("a1", "a2", "a3", "a4")), "ответ просрочен"


def test_no_since_is_the_window_start_of_the_node_that_closes_the_majority():
    c = M.candidate(5)
    c.set_own("uns", T0 - 5)
    n = c.tick(T0)[0].n
    c.view_in("a1", "uns", T0 + 1, n=n)
    assert c.no_since(T0 + 1) is None
    c.view_in("a2", "uns", T0 + 2, n=n)
    assert c.no_since(T0 + 2) == T0 + 2
    c.view_in("a3", "uns", T0 + 3, n=n)
    assert c.no_since(T0 + 3) == T0 + 2, "четвёртое «нет» начало большинства не сдвигает"


def test_idle_means_no_window_and_no_decision():
    c = M.candidate(3)
    assert c.idle(T0)
    c.view_in("a1", "uns", T0)
    n = c.tick(T0)[0].n
    assert c.idle(T0), "слово без круга — не окно"
    c.view_in("a1", "uns", T0 + 1, n=n)
    assert not c.idle(T0 + 1)
    assert c.idle(T0 + V), "голос истёк — окна нет"
    c.set_own("uns", T0 + V + 1)
    assert not c.idle(T0 + V + 1)


def test_infos_keep_the_last_note_of_each_gateway_of_the_ensembles():
    c = M.candidate(3)
    note = ProbeInfo(hs=3, flow=True, at="2026-11-02T14:07:10+03:00")
    c.view_in("a1", "see", T0, info=note)
    c.view_in("a1", "see", T0 + 1)
    c.view_in("a7", "see", T0 + 1, info=note)
    assert c.infos() == {"a1": note}
