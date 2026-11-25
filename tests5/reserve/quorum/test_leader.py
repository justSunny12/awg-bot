"""Машина лидера (`agent/quorum`, `leader()`): счёт «да» по действующему и предложенному ансамблю, отметка
удержания второго сервера, лишение кворума от момента его потери, старт, возврат, отъезд, эпоха по решению,
ближайший срок.

Цена ошибки: лидер, который держится без кворума дольше окна «да» и срока лишения, пишет, когда кандидат уже мог
забрать пользователей, — два писателя одной линии; срок, считаемый от такта, заметившего потерю, — то же на длину
такта; лидер, лишающийся кворума при половине «да» или при свежей отметке, — бот основы глохнет на ровном месте;
«да» под чужой эпохой или со взглядом `held` в счёте, отметка от шлюза — возврат к записи при живом новом
держателе; счёт по одному ансамблю при смене состава — лидер и кандидат с большинством по разным составам; старт с
правом записи — два писателя после перезапуска; эпоха по решению, ограждённая до первых голосов, — гость без права
записи ровно тогда, когда голосующие молчат.
"""
from __future__ import annotations

import itertools
import random

import pytest

from awgbot.agent.quorum import api
from awgbot.agent.quorum import model as qm
from awgbot.agent.wire.quorum.probe import Probe, ProbeInfo
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import EPOCH, G, T, T0

VIEWS = ("see", "sus", "uns", "held", "new", None)       # None — молчит
W, D, U = T.yes_window_s, T.down_s, T.unfence_s
A = M.ens(("b", "a1", "a2"))
B = M.ens(("b", "a1", "a2", "a3"), G + 1)


def _yes(ld, now):
    return ld.tally(now).yes


def _quorum(views, active, proposed=None):
    """Есть ли кворум при таких взглядах: машина на старте снимает ограждение первым же кворумом."""
    ld = api.leader("a", EPOCH, T)
    ld.set_members(active, proposed, 0.0)
    for n, w in views.items():
        if w is not None:
            M.probe(ld, n, w, T0)
    return ld.tick(T0) == "unfence"


def _by_deadline(ld, now, end):
    """Машину будят только в моменты `deadline()`; новых проб нет."""
    out = []
    for _ in range(1000):
        d = ld.deadline(now)
        if d is None or d > end:
            return out
        assert d >= now, "срок в прошлом"
        now = d
        out.append((now, ld.tick(now)))
        after = ld.deadline(now)
        assert after is None or after > now, f"срок не сдвинулся после побудки в {now - T0}"
    raise AssertionError("побудка по сроку не кончается")


def _first_fence(ld, start, end, step=T.tick_s):
    now = start
    while now <= end:
        if ld.tick(now) == "fence":
            return now
        now += step
    return None


# ── что считается «да» ───────────────────────────────────────────────────────

@pytest.mark.parametrize("v", [2, 3, 4, 5])
def test_only_see_is_a_yes_and_half_of_the_ensemble_is_a_quorum(v):
    """Все сочетания взглядов голосующих: кворум тогда и только тогда, когда «да» (только `see`) ≥ v/2; `sus`,
    `held`, `uns`, `new` и молчание — не «да»."""
    views = VIEWS if v <= 4 else ("see", "uns", "held", None)
    for combo in itertools.product(views, repeat=v):
        got = _quorum(dict(zip(M.voters(v), combo)), M.ens(M.voters(v)))
        assert got is (2 * combo.count("see") >= v), f"v={v} {combo}"


def test_only_my_epoch_counts_and_a_greater_one_is_adopt():
    ld = M.leading(2)
    assert M.probe(ld, "b", "see", T0 + 1, e=EPOCH - 1) == "count", "проба старой эпохи — в счёт (её «да» нет)"
    assert _yes(ld, T0 + 1) == ("a1",), "проба со старой эпохой засчитана"
    assert ld.views()["b"] == "see", "взгляд узла под старой эпохой не запомнен"
    assert M.probe(ld, "a1", "see", T0 + 2, e=EPOCH + 1) == "adopt"
    assert _yes(ld, T0 + 2) == (), "проба с эпохой больше моей засчитана"


@pytest.mark.parametrize("p", [Probe("b", G, "a1", EPOCH, "see", 1), Probe("a", G, "a3", EPOCH, "see", 1),
                               Probe("a", G, "b1", EPOCH, "see", 1)], ids=["чужая линия", "не в составе", "чужой шлюз"])
def test_a_foreign_line_or_node_is_ignored(p):
    ld = M.leader(2)
    assert ld.probe_in(p, T0) == "ignore"
    assert _yes(ld, T0) == () and ld.views() == {}


def test_before_the_first_ensembles_every_probe_is_ignored():
    ld = api.leader("a", EPOCH, T)
    assert ld.probe_in(Probe("a", G, "b", EPOCH, "see", 1), T0) == "ignore"
    assert ld.tick(T0) == "hold" and ld.fenced() and ld.deadline(T0) is None
    assert ld.tally(T0) == qm.Tally((), (), ()) and not ld.start_hopeful(T0)


def test_a_probe_older_than_the_window_is_not_counted():
    ld = M.leading(2)
    M.probe(ld, "b", "uns", T0)
    assert _yes(ld, T0 + W) == ("a1",), "проба ровно W назад ещё в окне"
    assert _yes(ld, T0 + W + 0.1) == ()


@pytest.mark.parametrize("g", [1, G - 1, G + 1, G + 50])
def test_the_generation_in_a_probe_does_not_matter(g):
    ld = M.leader(2)
    for n in M.voters(2):
        assert M.probe(ld, n, "see", T0, g=g) == "count"
    assert set(_yes(ld, T0)) == {"b", "a1"} and ld.tick(T0) == "unfence"


def test_tally_names_yes_no_and_silent_of_the_active_ensemble():
    ld = M.leader(4)
    M.probe(ld, "b", "see", T0)
    M.probe(ld, "a1", "uns", T0)
    t = ld.tally(T0)
    assert t == qm.Tally(yes=("b",), no=("a1",), silent=("a2", "a3"))
    ld.set_members(A, M.ens(("b", "a1", "a2", "a7"), G + 1), T0 + 1)
    M.probe(ld, "a7", "see", T0 + 1)
    assert ld.tally(T0 + 1) == qm.Tally(yes=("b",), no=("a1",), silent=("a2",)), "счёт для показа — по действующему"
    assert ld.tally(T0 + W + 0.1).silent == ("b", "a1", "a2")


def test_views_are_the_last_view_of_every_voter():
    ld = M.leading(3)
    M.probe(ld, "a1", "uns", T0 + 1)
    assert ld.views() == {"b": "see", "a1": "uns", "a2": "see"}


# ── лишение кворума ──────────────────────────────────────────────────────────

def test_a_cut_off_leader_woken_by_its_deadlines_is_fenced_exactly_at_window_plus_down():
    """Последние пробы пришли в t0: «да» истекают к t0 + 27, ограждение — в t0 + 42."""
    ld = M.leading(3)
    assert ld.deadline(T0) == T0 + W
    assert _by_deadline(ld, T0, T0 + 500) == [(T0 + W, "hold"), (T0 + W + D, "fence")]
    assert W + D == 42 and ld.fenced() and ld.role() == "fenced"
    assert ld.deadline(T0 + 100) is None, "огорожен и без кворума — ждать нечего"


@pytest.mark.parametrize("phase", [0, 1, 2.5, 4, 4.9])
def test_by_the_spare_tick_the_fence_comes_within_one_tick_after_the_term(phase):
    ld = M.leading(3)
    got = _first_fence(ld, T0 + phase, T0 + 100)
    assert got is not None and T0 + W + D <= got <= T0 + W + D + T.tick_s, got
    assert ld.tick(got + T.tick_s) == "hold", "лишение кворума повторилось"


def test_the_term_runs_from_the_probe_that_took_the_quorum_away():
    assert M.leading(3).tick(T0 + 300) == "fence", "срок пошёл от такта, заметившего потерю"
    ld = M.leading(3)
    M.probe(ld, "b", "uns", T0 + 3)
    M.probe(ld, "a1", "sus", T0 + 4)               # последняя проба узла решает: «да» осталось одно из трёх
    assert _yes(ld, T0 + 4) == ("a2",) and ld.deadline(T0 + 4) == T0 + 4 + D
    assert ld.tick(T0 + 10) == "hold" and ld.tick(T0 + 4 + D - 0.1) == "hold"
    assert ld.tick(T0 + 4 + D) == "fence"


def test_a_return_of_the_quorum_starts_the_down_term_anew():
    ld = M.leading(3)
    M.probe(ld, "b", "uns", T0 + 1)
    M.probe(ld, "a1", "uns", T0 + 1)
    M.probe(ld, "a1", "see", T0 + 14)
    M.probe(ld, "a1", "uns", T0 + 15)
    assert ld.tick(T0 + 1 + D) == "hold" and ld.tick(T0 + 15 + D - 0.1) == "hold"
    assert ld.tick(T0 + 15 + D) == "fence"


@pytest.mark.parametrize("only_see", [True, False], ids=["истечением", "и словом"])
@pytest.mark.parametrize("seed", range(25))
def test_random_probes_never_fence_sooner_than_down_seconds_after_the_quorum_was_lost(seed, only_see):
    """Случайные пробы, перерывы связи и такты. Ограждение — не раньше `down_s` после последнего момента кворума;
    кворум кончился истечением — этот момент есть приход пробы + окно «да», то есть ограждение не раньше чем через
    `yes_window_s + down_s` после прихода пробы, на которой кворум держался. И не позже первого такта за сроком."""
    assert _random_run(seed, only_see) >= 0


def test_the_random_runs_do_fence():
    assert sum(_random_run(seed, True) for seed in range(5)) > 5


def _random_run(seed, only_see):
    rnd = random.Random(seed)
    v = rnd.choice([2, 3, 4, 5])
    nodes = M.voters(v)
    ld = M.leader(v)
    last, log, good, quiet, fences = {}, set(), {}, 0, 0
    for t in range(1000, 2500):
        if t >= quiet and rnd.random() < 0.02:
            quiet = t + rnd.randint(20, 90)
        if t >= quiet:
            for n in nodes:
                if rnd.random() < 0.12:
                    w = "see" if only_see or rnd.random() < 0.8 else rnd.choice(["uns", "sus", "held"])
                    last[n] = (t, w)
                    log.add(t)
                    M.probe(ld, n, w, float(t))
        good[t] = 2 * sum(1 for at, w in last.values() if w == "see" and t <= at + W) >= v
        if rnd.random() < 0.5:
            step = ld.tick(float(t))
            if step == "fence":
                fences += 1
                tq = max(x for x in good if good[x])
                assert t - tq >= D, f"seed={seed}: ограждение через {t - tq} с после кворума"
                if only_see:
                    assert tq - W in log and t >= (tq - W) + W + D, f"seed={seed}: {tq}"
            gone = t - D >= 1000 and not any(good[x] for x in range(t - D, t + 1))
            assert not (gone and not ld.fenced()), f"seed={seed}: кворума нет {D} с, лидер пишет в {t}"
    return fences


# ── два ансамбля ─────────────────────────────────────────────────────────────

def test_with_two_ensembles_the_quorum_needs_half_in_each():
    b5 = M.ens(("b", "a1", "a2", "a3", "a4"), G + 1)
    see = lambda *nodes: {n: "see" for n in nodes}          # noqa: E731
    assert _quorum(see("b", "a1"), A), "подготовка: половина действующего"
    assert not _quorum(see("b", "a1"), A, b5), "половины предложенного нет, а кворум есть"
    assert not _quorum(see("a3", "a4", "a2"), A, b5), "половины действующего нет, а кворум есть"
    assert _quorum(see("b", "a1", "a3"), A, b5), "узлы обоих ансамблей не сочтены в обоих"
    other = M.ens(("b", "a3", "a4"), G + 1)
    assert not _quorum(see("a3", "a4"), A, other) and not _quorum(see("a1", "a2"), A, other)
    assert _quorum(see("b", "a1", "a3"), A, other)
    assert not _quorum(see("b"), A, other), "один узел в обоих — не половина ни там, ни там"


def test_a_change_of_ensembles_does_not_reset_the_down_term():
    ld = M.leading(3)
    M.probe(ld, "b", "uns", T0 + 5)
    M.probe(ld, "a1", "uns", T0 + 5)
    ld.set_members(A, B, T0 + 10)
    ld.set_members(B, None, T0 + 12)
    assert ld.tick(T0 + 5 + D - 0.1) == "hold"
    assert ld.tick(T0 + 5 + D) == "fence"


def test_a_change_of_ensembles_does_not_start_the_down_term():
    ld = M.leading(3)
    now = T0
    while now < T0 + 200:
        for n in ("b", "a1", "a2"):
            M.probe(ld, n, "see", now)                     # голосующие ещё шлют прежнее поколение
        if now == T0 + 20:
            ld.set_members(A, B, now)
        if now == T0 + 100:
            ld.set_members(B, None, now)
        assert ld.tick(now) == "hold" and ld.tick(now + 9.9) == "hold" and not ld.fenced(), now - T0
        now += 10
    r = ld.reply_for(Probe("a", G, "a1", EPOCH, "see", 1), now - 10)
    assert (r.g, r.y, r.v) == (G + 1, 3, 4)


def test_ensembles_that_leave_no_quorum_start_the_term_at_their_moment():
    ld = M.leading(3)
    ld.set_members(A, M.ens(("b", "a3", "a4", "a5"), G + 1), T0 + 10)
    assert ld.deadline(T0 + 10) == T0 + 10 + D
    assert ld.tick(T0 + 10 + D - 0.1) == "hold" and ld.tick(T0 + 10 + D) == "fence"


def test_a_removed_voter_stops_counting_at_once_and_its_probes_are_ignored():
    ld = M.leading(3)
    ld.set_members(M.ens(("b", "a1"), G + 1), None, T0 + 1)
    assert _yes(ld, T0 + 1) == ("b", "a1") and "a2" not in ld.views()
    assert M.probe(ld, "a2", "see", T0 + 2) == "ignore"


def test_reply_carries_role_epoch_and_the_count_of_the_active_ensemble():
    ld = M.leader(3)
    ld.set_members(A, B, 0.0)
    p = Probe("a", G + 7, "a1", EPOCH, "see", 777)
    ld.probe_in(p, T0)
    M.probe(ld, "a3", "see", T0)
    r = ld.reply_for(p, T0)
    assert (r.l, r.g, r.e, r.r, r.s, r.y, r.v) == ("a", G, EPOCH, "fenced", 777, 1, 3)
    M.probe(ld, "b", "see", T0)
    assert ld.tick(T0) == "unfence"
    r = ld.reply_for(p, T0)
    assert (r.r, r.y, r.v) == ("lead", 2, 3)


def test_reply_carries_the_info_given():
    ld = M.leading(2)
    p, info = Probe("a", G, "a1", EPOCH, "see", 5), ProbeInfo(hs=3, flow=True, at="2026-11-19T12:00:00+03:00")
    assert ld.reply_for(p, T0, info).i == info and ld.reply_for(p, T0).i == ProbeInfo()


# ── отметка удержания ────────────────────────────────────────────────────────

def _kept_by_mark(m):
    """Шлюзы лидера не видят, он держится отметкой второго сервера; последняя отметка пришла в `m`."""
    ld = M.leading(3, at=m - 20)
    for now in (m - 10, m):
        for n in ("a1", "a2"):
            M.probe(ld, n, "uns", now)
        M.probe(ld, "b", "see", now, h=True)
        assert ld.tick(now) == "hold"
    return ld


def test_the_hold_mark_of_the_second_server_keeps_the_quorum_without_half_yes():
    ld = M.leading(3)
    now = T0 + 5
    while now <= T0 + 305:
        for n in ("a1", "a2"):
            M.probe(ld, n, "uns", now)
        M.probe(ld, "b", "see", now, h=True)
        assert ld.tick(now) == "hold" and ld.tick(now + 9.9) == "hold", f"огорожен при свежей отметке в {now - T0}"
        assert ld.held(now + 9.9) and _yes(ld, now) == ("b",)
        now += 10
    assert not ld.fenced() and ld.role() == "lead"


def test_without_a_new_mark_the_fence_comes_window_plus_down_after_the_last_one():
    m = T0 + 50
    ld = _kept_by_mark(m)
    M.probe(ld, "b", "see", m + 10)                        # второй сервер видит, но отметки больше не ставит
    assert ld.held(m + W) and not ld.held(m + W + 0.1)
    assert ld.deadline(m + 10) == m + W
    assert _by_deadline(ld, m + 10, m + 200) == [(m + W, "hold"), (m + W + D, "fence")]
    for phase in (0, 1, 2.5, 4.9):
        got = _first_fence(_kept_by_mark(m), m + phase, m + 200)
        assert got is not None and m + W + D <= got <= m + W + D + T.tick_s, (phase, got - m)


def test_a_mark_in_a_gateway_probe_is_not_listened():
    ld = M.leading(3)
    M.probe(ld, "b", "uns", T0 + 1)
    M.probe(ld, "a2", "uns", T0 + 1)
    M.probe(ld, "a1", "see", T0 + 1, h=True)
    assert not ld.held(T0 + 1)
    assert ld.tick(T0 + 1 + D - 0.1) == "hold" and ld.tick(T0 + 1 + D) == "fence"


@pytest.mark.parametrize("e", [EPOCH - 1, EPOCH + 1])
def test_a_mark_under_another_epoch_is_not_listened(e):
    ld = M.leading(3)
    for n in ("a1", "a2"):
        M.probe(ld, n, "uns", T0 + 1)
    M.probe(ld, "b", "see", T0 + 1, e=e, h=True)
    assert not ld.held(T0 + 1)
    assert ld.tick(T0 + 1 + D) == "fence"


def test_a_mark_of_a_server_outside_the_ensembles_is_gone_with_it():
    ld = _kept_by_mark(T0)
    ld.set_members(M.ens(("a1", "a2"), G + 1), None, T0 + 1)
    assert not ld.held(T0 + 1) and ld.tick(T0 + 1 + D) == "fence"


def test_a_fenced_leader_returns_by_the_mark_in_the_usual_unfence_term():
    ld = M.leading(3)
    for n in M.voters(3):
        M.probe(ld, n, "uns", T0 + 1)
    assert ld.tick(T0 + 1 + D) == "fence"
    t1 = T0 + 100
    for dt in (0, 10, 20):
        M.probe(ld, "b", "see", t1 + dt, h=True)
    assert ld.tick(t1 + U - 0.1) == "hold" and ld.tick(t1 + U) == "unfence"


# ── старт и возврат ──────────────────────────────────────────────────────────

def test_the_leader_starts_without_the_right_to_write():
    ld = M.leader(2)
    assert ld.fenced() and ld.role() == "fenced" and ld.starting()
    assert ld.tick(T0) == "hold" and ld.deadline(T0) is None


def test_the_first_quorum_lifts_the_start_fence_at_once():
    ld = M.leader(3)
    M.probe(ld, "b", "see", T0)
    assert ld.tick(T0) == "hold", "одно «да» из трёх сняло стартовое ограждение"
    M.probe(ld, "a1", "see", T0 + 1)
    assert ld.deadline(T0 + 1) == T0 + 1
    assert ld.tick(T0 + 1) == "unfence"
    assert ld.role() == "lead" and not ld.starting() and not ld.fenced()
    assert ld.tick(T0 + 2) == "hold"


def test_start_hopeful_while_silent_voters_could_still_make_a_quorum():
    ld = M.leader(3)
    assert ld.start_hopeful(T0)
    M.probe(ld, "b", "uns", T0)
    assert ld.start_hopeful(T0), "двое ещё не начали — половина возможна"
    M.probe(ld, "a1", "uns", T0)
    assert not ld.start_hopeful(T0), "одного молчащего на половину не хватит"
    M.probe(ld, "a2", "see", T0)
    assert not ld.start_hopeful(T0), "все сказали — надеяться не на кого"


def test_after_a_fence_the_return_needs_u_seconds_of_quorum_from_the_probe_that_gave_it():
    ld = M.leading(2)
    M.probe(ld, "b", "uns", T0 + 1)
    M.probe(ld, "a1", "uns", T0 + 1)
    assert ld.tick(T0 + 1 + D) == "fence"
    t1 = T0 + 100
    M.probe(ld, "b", "see", t1)
    assert ld.deadline(t1) == t1 + W, "«да» истечёт раньше срока возврата — срока возврата нет"
    M.probe(ld, "b", "see", t1 + 20)
    assert ld.deadline(t1 + 20) == t1 + U
    assert ld.tick(t1 + 25) == "hold" and ld.tick(t1 + U - 0.1) == "hold"
    assert ld.tick(t1 + U) == "unfence"
    assert ld.tick(t1 + U + 5) == "hold"


def test_a_gap_in_the_quorum_starts_the_return_term_anew():
    ld = M.leading(2)
    M.probe(ld, "b", "uns", T0 + 1)
    M.probe(ld, "a1", "uns", T0 + 1)
    assert ld.tick(T0 + 1 + D) == "fence"
    t1 = T0 + 100
    M.probe(ld, "b", "see", t1)
    M.probe(ld, "b", "see", t1 + W + 1)                    # между пробами «да» истекло
    M.probe(ld, "b", "see", t1 + W + 21)
    assert ld.tick(t1 + U) == "hold" and ld.tick(t1 + W + 1 + U - 0.1) == "hold"
    assert ld.tick(t1 + W + 1 + U) == "unfence"


def test_held_votes_do_not_bring_a_fenced_leader_back():
    ld = M.leading(3)
    for n in M.voters(3):
        M.probe(ld, n, "uns", T0 + 1)
    assert ld.tick(T0 + 1 + D) == "fence"
    now = T0 + 30
    while now < T0 + 600:
        for n in ("a1", "a2"):
            M.probe(ld, n, "held", now)
        M.probe(ld, "b", "see", now, e=EPOCH + 1)
        assert ld.tick(now) == "hold", f"возврат по held в {now - T0}"
        now += 5
    assert ld.fenced()


def test_fence_now_restarts_the_count():
    ld = M.leading(2)
    ld.fence_now(T0 + 1)
    assert ld.fenced() and not ld.starting()
    M.probe(ld, "b", "see", T0 + 20)
    assert ld.tick(T0 + 2) == "hold" and ld.tick(T0 + 1 + U - 0.1) == "hold", "после ограждения извне — без окна U"
    assert ld.tick(T0 + 1 + U) == "unfence"


def test_unfence_now_gives_the_right_back_and_the_loss_term_runs_from_that_moment():
    """Цена ошибки: право записи вернули без кворума (рычаг, возврат пользователей), а машина осталась ограждённой —
    шага `fence` не будет никогда, сервер пишет без голосов."""
    ld = M.leader(3)                                  # старт: ограждена, кворума нет с нуля
    ld.unfence_now(T0)
    assert not ld.fenced() and not ld.starting()
    assert ld.deadline(T0) == T0 + T.down_s, "срок лишения — от возврата права, а не от пропажи кворума"
    assert ld.tick(T0 + T.down_s - 0.1) == "hold"
    assert ld.tick(T0 + T.down_s) == "fence"


def test_unfence_now_again_does_not_move_the_loss_term():
    ld = M.leader(3)
    ld.unfence_now(T0)
    ld.unfence_now(T0 + 10)                           # потребитель сверяет машину каждым тактом
    assert ld.tick(T0 + T.down_s) == "fence"


def test_unfence_now_with_a_quorum_gives_no_unfence_step_and_loses_it_by_the_usual_term():
    ld = M.leader(3)
    for n in ("b", "a1"):
        M.probe(ld, n, "see", T0)
    ld.unfence_now(T0 + 1)
    assert ld.tick(T0 + 1) == "hold", "право уже у потребителя: шага `unfence` нет"
    assert ld.tick(T0 + T.yes_window_s + T.down_s - 0.1) == "hold"
    assert ld.tick(T0 + T.yes_window_s + T.down_s) == "fence"


def test_unfence_now_of_an_unarmed_machine_waits_for_the_first_quorum():
    ld = M.leader(3)
    ld.arm(False)
    ld.unfence_now(T0)
    assert not ld.fenced() and ld.deadline(T0) is None
    assert ld.tick(T0 + 10 * T.down_s) == "hold"


def test_set_epoch_moves_the_counted_epoch():
    ld = M.leading(2)
    ld.set_epoch(EPOCH + 1)
    assert _yes(ld, T0) == (), "«да» под прежней эпохой в счёте"
    assert M.probe(ld, "a1", "see", T0 + 1, e=EPOCH + 1) == "count"
    assert _yes(ld, T0 + 1) == ("a1",) and ld.tick(T0 + 1) == "hold" and not ld.fenced()
    assert ld.reply_for(Probe("a", G, "a1", EPOCH + 1, "see", 1), T0 + 1).e == EPOCH + 1


def test_a_quorum_under_the_former_epoch_does_not_run_the_return_term():
    """Огорожен, кворум под прежней эпохой держится (половина — один из двух); проба второго узла уже несёт новую
    эпоху. Эпоха сменилась — кворум под ней есть сразу, но срок возврата идёт заново, с первого входа после смены,
    а не от кворума под прежней эпохой."""
    ld = M.leading(2)
    ld.fence_now(T0 + 1)
    for dt in (10, 20):
        M.probe(ld, "a1", "see", T0 + dt)
    assert M.probe(ld, "b", "see", T0 + 25, e=EPOCH + 1) == "adopt"
    ld.set_epoch(EPOCH + 1)
    t1 = T0 + 1 + U
    assert ld.tick(t1) == "hold", "срок возврата сочтён с кворумом под прежней эпохой"
    M.probe(ld, "b", "see", T0 + 45, e=EPOCH + 1)
    assert ld.tick(t1 + U - 0.1) == "hold" and ld.tick(t1 + U) == "unfence"


# ── отъезд и эпоха по решению ────────────────────────────────────────────────

def test_away_is_role_follow_and_does_not_compare_the_epoch():
    ld = M.leading(2)
    ld.away(True)
    assert ld.role() == "follow"
    assert M.probe(ld, "a1", "see", T0 + 1, e=EPOCH + 5) == "count", "в отъезде эпоха пробы сверяется"
    assert "a1" in _yes(ld, T0 + 1), "в отъезде «да» под эпохой гостя не сочтено"
    ld.away(False)
    assert ld.role() == "lead" and _yes(ld, T0 + 1) == ("b",)


@pytest.mark.parametrize("v", [2, 3, 4])
def test_an_unarmed_epoch_is_not_fenced_without_votes(v):
    ld = M.leading(v)
    ld.arm(False)
    for dt in (0, D, W + D, 3600):
        assert ld.tick(T0 + 1000 + dt) == "hold" and not ld.fenced(), f"без голосов ограждён через {dt} с"
    assert ld.role() == "lead" and ld.deadline(T0 + 5000) is None


def test_the_first_quorum_arms_and_then_its_loss_fences():
    ld = M.leading(2)
    ld.arm(False)
    t = T0 + 1000
    assert ld.tick(t - 1) == "hold"
    M.probe(ld, "a1", "see", t)
    assert ld.tick(t) == "hold" and not ld.fenced()
    assert ld.tick(t + W + D - 0.1) == "hold"
    assert ld.tick(t + W + D) == "fence" and ld.fenced()


def test_less_than_half_does_not_arm():
    ld = M.leading(3)
    ld.arm(False)
    t = T0 + 1000
    assert ld.tick(t - 1) == "hold"
    M.probe(ld, "a1", "see", t)
    assert ld.tick(t) == "hold"
    assert ld.tick(t + W + D + 1) == "hold" and not ld.fenced(), "одно «да» из трёх привело правило в силу"
