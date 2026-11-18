"""Машина лидера (`agent/quorum`, `leader()`): счёт «да», лишение кворума, случай 3, старт, возврат, отъезд,
эпоха по решению.

Цена ошибки: лидер, который держится при «да» < v/2, пишет, когда кандидат уже мог забрать пользователей, — два
писателя одной линии; лидер, лишающийся кворума при «да» ≥ v/2, — бот основы глохнет на ровном месте; «да» под
чужой эпохой, прежним поколением после окна или со взглядом `held` в счёте — возврат к записи при живом новом
держателе; старт с правом записи — то же после перезапуска; эпоха по решению, ограждённая до первых голосов, —
гость без права записи ровно тогда, когда голосующие молчат.
"""
from __future__ import annotations

import itertools

import pytest

from awgbot.agent.quorum import model as qm
from awgbot.agent.wire.quorum.probe import Probe
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import EPOCH, G, T, T0

VIEWS = ("see", "sus", "uns", "held", "new", None)       # None — молчит


def _yes(ld, now):
    return ld.tally(now).yes


@pytest.mark.parametrize("v", [2, 3, 4, 5, 6])
def test_truth_table_of_the_leader(v):
    """Все сочетания взглядов голосующих, v = 2…6 (ансамбли 3–7 узлов): лидер держится тогда и только тогда, когда
    «да» (только `see`) ≥ v/2 либо среди «да» кандидат (случай 3: держится T_down_rf); иначе через T_down —
    `fence`."""
    views = VIEWS if v <= 4 else ("see", "uns", "held", None)
    for combo in itertools.product(views, repeat=v):
        ld = M.leading(v)
        for node, w in zip(M.voters(v), combo):
            if w is not None:
                M.probe(ld, node, w, T0)
        yes = sum(1 for w in combo if w == "see")
        assert len(_yes(ld, T0)) == yes, f"v={v} {combo}: счёт «да»"
        r0, r1 = ld.tick(T0), ld.tick(T0 + T.down_s)
        if qm.half_or_more(yes, v) or combo[0] == "see":
            assert (r0, r1) == ("hold", "hold"), f"v={v} {combo}: ({r0}, {r1})"
            assert not ld.fenced() and ld.role() == "lead"
        else:
            assert (r0, r1) == ("hold", "fence"), f"v={v} {combo}: ({r0}, {r1})"
            assert ld.fenced() and ld.role() == "fenced"


@pytest.mark.parametrize("v", [3, 4, 5])
def test_case_three_holds_for_down_rf_while_the_candidate_sees(v):
    ld = M.leading(v)
    for n in M.voters(v)[1:]:
        M.probe(ld, n, "uns", T0)
    fenced_at, now = None, T0
    while now <= T0 + 1000:
        if (now - T0) % 15 == 0:
            M.probe(ld, "b", "see", now)
        if ld.tick(now) == "fence":
            fenced_at = now
            break
        now += T.tick_s
    assert fenced_at == T0 + T.down_rf_s


def test_case_three_falls_back_to_t_down_when_the_candidate_stops_seeing():
    ld = M.leading(3)
    for n in ("a1", "a2"):
        M.probe(ld, n, "uns", T0)
    M.probe(ld, "b", "see", T0)
    assert ld.tick(T0) == "hold" and ld.tick(T0 + 20) == "hold"
    M.probe(ld, "b", "uns", T0 + 25)
    assert ld.tick(T0 + 25) == "fence"


# ── что считается «да» ───────────────────────────────────────────────────────

def test_only_my_epoch_counts_and_a_greater_one_is_adopt():
    ld = M.leading(2)
    assert M.probe(ld, "b", "see", T0, e=EPOCH - 1) == "count", "проба старой эпохи — в счёт (её «да» не засчитается)"
    assert M.probe(ld, "a1", "see", T0) == "count"
    assert _yes(ld, T0) == ("a1",), "проба со старой эпохой засчитана"
    assert M.probe(ld, "b", "see", T0 + 1, e=EPOCH + 1) == "adopt"
    assert _yes(ld, T0 + 1) == ("a1",), "проба с эпохой больше моей засчитана"


@pytest.mark.parametrize("p", [Probe("b", G, "a1", EPOCH, "see", 1), Probe("a", G, "a3", EPOCH, "see", 1),
                               Probe("a", G, "b1", EPOCH, "see", 1)], ids=["чужая линия", "не в составе", "чужой шлюз"])
def test_a_foreign_line_or_node_is_ignored(p):
    ld = M.leading(2)
    assert ld.probe_in(p, T0) == "ignore"
    assert _yes(ld, T0) == ()


def test_a_probe_older_than_the_window_is_not_counted():
    ld = M.leading(2)
    M.probe(ld, "a1", "see", T0)
    assert len(_yes(ld, T0 + T.yes_window_s)) == 1, "проба ровно W назад ещё в окне"
    assert len(_yes(ld, T0 + T.yes_window_s + 1)) == 0


def test_the_last_probe_wins_and_held_is_never_a_yes():
    ld = M.leading(2)
    M.probe(ld, "a1", "see", T0)
    M.probe(ld, "a1", "sus", T0 + 5)
    M.probe(ld, "b", "held", T0 + 5)
    assert _yes(ld, T0 + 5) == ()


def test_the_previous_generation_counts_only_inside_the_grace_window():
    ld = M.leading(2)
    ld.set_members(M.voters(2), 2, G + 1, T0)
    M.probe(ld, "b", "see", T0 + 10, g=G)
    M.probe(ld, "a1", "see", T0 + 10, g=G - 1)
    assert _yes(ld, T0 + 10) == ("b",), "g − 2 или прежнее поколение вне окна"
    M.probe(ld, "b", "see", T0 + T.grace_s, g=G)
    assert _yes(ld, T0 + T.grace_s) == ()
    M.probe(ld, "b", "see", T0 + T.grace_s, g=G + 1)
    assert _yes(ld, T0 + T.grace_s) == ("b",)


def test_tally_names_yes_no_and_silent():
    ld = M.leading(4)
    M.probe(ld, "b", "see", T0)
    M.probe(ld, "a1", "uns", T0)
    t = ld.tally(T0)
    assert t.yes == ("b",) and "a1" in t.no
    assert set(t.yes) | set(t.no) | set(t.silent) == set(M.voters(4))
    assert not set(t.yes) & set(t.no) and not set(t.no) & set(t.silent)


# ── T_down ───────────────────────────────────────────────────────────────────

def test_fence_after_down_seconds_of_continuous_minority_and_only_once():
    ld = M.leading(3)
    for n, w in (("b", "uns"), ("a1", "uns"), ("a2", "see")):
        M.probe(ld, n, w, T0)
    assert ld.tick(T0) == "hold" and ld.tick(T0 + T.down_s - 1) == "hold"
    assert ld.tick(T0 + T.down_s) == "fence"
    assert ld.tick(T0 + T.down_s + 5) == "hold", "лишение кворума повторилось"


def test_a_short_dip_restarts_the_down_timer():
    ld = M.leading(3)
    M.probe(ld, "b", "uns", T0)
    M.probe(ld, "a1", "uns", T0)
    ld.tick(T0)
    M.probe(ld, "a1", "see", T0 + 15)
    M.probe(ld, "a2", "see", T0 + 15)
    ld.tick(T0 + 15)
    M.probe(ld, "a1", "uns", T0 + 16)
    assert ld.tick(T0 + 16) == "hold" and ld.tick(T0 + 25) == "hold"
    assert ld.tick(T0 + 36) == "fence"


# ── старт и возврат ──────────────────────────────────────────────────────────

def test_the_leader_starts_without_the_right_to_write():
    ld = M.leader(2)
    assert ld.fenced() and ld.role() == "fenced" and ld.starting()
    assert ld.tick(T0) == "hold"


def test_start_needs_half_or_more():
    ld = M.leader(3)
    M.probe(ld, "b", "see", T0)
    assert ld.tick(T0) == "hold", "одно «да» из трёх сняло стартовое ограждение"
    M.probe(ld, "a1", "see", T0 + 1)
    assert ld.tick(T0 + 1) == "unfence"
    assert ld.role() == "lead" and not ld.starting()


def test_start_hopeful_while_silent_voters_could_still_make_a_majority():
    ld = M.leader(3)
    assert ld.start_hopeful(T0)
    for n in M.voters(3):
        M.probe(ld, n, "uns", T0)
    assert not ld.start_hopeful(T0), "все сказали «не вижу» — большинство «да» уже невозможно"


def test_after_a_fence_the_return_needs_u_seconds_of_majority():
    ld = M.leading(2)
    M.probe(ld, "b", "uns", T0)
    M.probe(ld, "a1", "uns", T0)
    ld.tick(T0)
    assert ld.tick(T0 + T.down_s) == "fence"
    t1 = T0 + 100
    M.probe(ld, "b", "see", t1)
    assert ld.tick(t1) == "hold" and ld.tick(t1 + T.unfence_s - 1) == "hold"
    M.probe(ld, "b", "see", t1 + 20)
    assert ld.tick(t1 + T.unfence_s) == "unfence"
    assert ld.tick(t1 + T.unfence_s + 5) == "hold"


def test_held_votes_do_not_bring_a_fenced_leader_back():
    ld = M.leading(3)
    for n in M.voters(3):
        M.probe(ld, n, "uns", T0)
    ld.tick(T0)
    assert ld.tick(T0 + T.down_s) == "fence"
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
    M.probe(ld, "b", "see", T0)
    ld.fence_now(T0)
    assert ld.fenced()
    assert ld.tick(T0 + 1) == "hold", "после ограждения извне возврат без окна U"


def test_reply_carries_role_count_generation_and_epoch():
    ld = M.leader(3)
    p = Probe("a", G, "a1", EPOCH, "see", 777)
    ld.probe_in(p, T0)
    r = ld.reply_for(p, T0)
    assert (r.l, r.g, r.e, r.r, r.s, r.y, r.v) == ("a", G, EPOCH, "fenced", 777, 1, 3)
    M.probe(ld, "b", "see", T0)
    ld.tick(T0)
    r = ld.reply_for(p, T0)
    assert (r.r, r.y) == ("lead", 2)


def test_reply_carries_the_info_given():
    from awgbot.agent.wire.quorum.probe import ProbeInfo
    ld = M.leading(2)
    p = Probe("a", G, "a1", EPOCH, "see", 5)
    info = ProbeInfo(hs=3, flow=True, at="2026-11-19T12:00:00+03:00")
    assert ld.reply_for(p, T0, info).i == info


def test_set_epoch_moves_the_counted_epoch():
    ld = M.leading(2)
    ld.set_epoch(EPOCH + 1)
    assert M.probe(ld, "a1", "see", T0, e=EPOCH + 1) == "count"
    assert ld.reply_for(Probe("a", G, "a1", EPOCH + 1, "see", 1), T0).e == EPOCH + 1


def test_a_removed_voter_stops_counting_at_once():
    ld = M.leading(3)
    for n in M.voters(3):
        M.probe(ld, n, "see", T0)
    ld.set_members(("b", "a1"), 2, G + 1, T0 + 1)
    assert set(_yes(ld, T0 + 1)) == {"b", "a1"}


def test_views_are_the_last_view_of_every_voter():
    ld = M.leading(3)
    M.probe(ld, "a1", "uns", T0)
    assert ld.views()["a1"] == "uns" and ld.views()["b"] == "see"


# ── отъезд и эпоха по решению ────────────────────────────────────────────────

def test_away_is_role_follow_and_does_not_compare_the_epoch():
    ld = M.leading(2)
    ld.away(True)
    assert ld.role() == "follow"
    assert M.probe(ld, "a1", "see", T0, e=EPOCH + 5) == "count", "в отъезде эпоха пробы сверяется"
    ld.away(False)
    assert ld.role() in ("lead", "fenced")


@pytest.mark.parametrize("v", [2, 3, 4])
def test_an_unarmed_epoch_is_not_fenced_without_votes(v):
    ld = M.leading(v)
    ld.arm(False)
    for dt in (0, T.down_s, T.down_rf_s + T.yes_window_s, 3600):
        assert ld.tick(T0 + 1000 + dt) == "hold" and not ld.fenced(), f"без голосов ограждён через {dt} с"
    assert ld.role() == "lead"


def test_the_first_majority_arms_and_then_its_loss_fences():
    ld = M.leading(2)
    ld.arm(False)
    t = T0 + 1000
    M.probe(ld, "a1", "see", t)
    assert ld.tick(t) == "hold" and not ld.fenced()
    lost = t + T.yes_window_s + 1
    assert ld.tick(lost) == "hold"
    assert ld.tick(lost + T.down_s) == "fence" and ld.fenced()


def test_less_than_half_does_not_arm():
    ld = M.leading(3)
    ld.arm(False)
    t = T0 + 1000
    M.probe(ld, "a1", "see", t)
    assert ld.tick(t) == "hold"
    assert ld.tick(t + T.down_s + 1) == "hold" and not ld.fenced(), "одно «да» из трёх привело правило в силу"
