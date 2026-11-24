"""Машина голосующего (`agent/quorum`, `voter()`): взгляд по ответам на пробы, досылки, «не вижу» по третьему
пропуску и по запасному сроку, слепота своего сокета, обязательство «нет», ответ на «забираю», известная эпоха,
пауза лидера, ближайший срок.

Цена ошибки: взгляд, не переходящий в `sus` при пропавшем ответе, — пробы с «вижу» держат лидера, которого
голосующий уже не видит, и тот же голос уходит кандидату «нет» (голос дважды); «не вижу» раньше, чем истекло «да»
последней пробы с «вижу», — кандидат решает при ещё не огороженном лидере; «вижу» по одному случайному ответу —
дребезг; своя слепота, принятая за молчание лидера, — ложное «не вижу» и переезд; обязательство, которое снимает
чужое слово, — лидер набирает «да» при идущем решении; подтверждение «забираю» от видящего лидера или без
обязательства — два писателя одной линии; пауза, снятая ответом до остановки, — переезд посреди планового
обновления; срок, который побудка в отданный момент не застаёт, — машина стоит до запасного такта.
"""
from __future__ import annotations

import random

import pytest

from awgbot.agent.quorum import api
from awgbot.agent.quorum import model as qm
from awgbot.agent.wire.quorum.probe import Reply
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import EPOCH, T, T0

DUE = qm.ProbeDue()


def _views(steps):
    return [s.view for s in steps if isinstance(s, qm.Viewed)]


def _ticks(vt, start, end, step=1.0, probe=True):
    out, now = [], start
    while now <= end:
        steps = vt.tick(now)
        out += [(now, s) for s in steps]
        if probe and DUE in steps:
            vt.probe_out(now, T.probe_s)
        now += step
    return out


def _by_deadline(vt, now, end, interval=T.probe_s):
    """Машину будят только в моменты `deadline()`; на `ProbeDue` проба уходит, ответов нет."""
    out = []
    for _ in range(10_000):
        d = vt.deadline(now)
        if d is None or d > end:
            return out
        assert d >= now, "срок в прошлом"
        now = d
        steps = vt.tick(now)
        out += [(now, s) for s in steps]
        if DUE in steps:
            vt.probe_out(now, interval)
        after = vt.deadline(now)
        assert after is None or after > now, f"срок не сдвинулся после побудки в {now - T0}"
    raise AssertionError("побудка по сроку не кончается")


def _unseeing():
    vt = M.voter()
    _ticks(vt, T0, T0 + 49, probe=False)
    assert vt.view() == "uns"
    return vt


# ── взгляд: «вижу», пропуск, досылки, «не вижу» ───────────────────────────────

def test_new_voter_view_is_new_and_due_a_probe():
    vt = M.voter()
    assert vt.view() == "new" and vt.probe_view() == "new"
    assert DUE in vt.tick(T0)


def test_see_from_new_needs_two_replies_and_the_second_probe_comes_in_resend_seconds():
    vt = M.voter()
    assert _views(M.answered(vt, T0)) == [] and vt.view() == "new", "«вижу» по одному ответу"
    assert vt.deadline(T0 + 0.1) == T0 + 0.1 + T.resend_s, "вторая проба после первого ответа ждёт плановой"
    assert DUE not in vt.tick(T0 + 4) and DUE in vt.tick(T0 + 0.1 + T.resend_s)
    assert _views(M.answered(vt, T0 + 15)) == ["see"]
    assert vt.probe_view() == "see"


def test_scale_of_a_lost_leader_sus_two_resends_uns_at_exact_moments():
    """Проба в t: `sus` в t + 3, досылки в t + 4 и t + 8 (от отправки предыдущей пробы, со взглядом `sus`), `uns`
    в t + 11."""
    vt = M.seeing()
    t = T0 + 30
    assert vt.probe_view() == "see"
    vt.probe_out(t, T.probe_s)
    assert vt.tick(t + T.reply_s - 0.1) == ()
    assert vt.tick(t + T.reply_s) == (qm.Viewed("sus"),), "первый пропуск — `sus`, досылка ещё не пора"
    assert vt.view() == "sus" and vt.since() == t + 3
    assert vt.tick(t + 3.9) == () and vt.tick(t + T.resend_s) == (DUE,)
    assert vt.probe_view() == "sus", "досылка несёт «вижу»"
    vt.probe_out(t + 4, T.probe_s)
    assert vt.tick(t + 6.9) == () and vt.tick(t + 7) == (), "второй пропуск взгляд не меняет"
    assert vt.tick(t + 7.9) == () and vt.tick(t + 2 * T.resend_s) == (DUE,)
    assert vt.probe_view() == "sus"
    vt.probe_out(t + 8, T.probe_s)
    assert vt.tick(t + 10.9) == ()
    assert vt.tick(t + T.detect_s) == (qm.Viewed("uns"),)
    assert T.detect_s == 11 and vt.view() == "uns" and vt.since() == t + 11


def test_woken_only_at_its_deadlines_the_machine_walks_the_same_scale():
    """Такта нет: машину будят только в моменты `deadline()` — шкала та же, и дальше шаги из «не вижу»."""
    vt = M.seeing()
    ev = _by_deadline(vt, T0 + 16, T0 + 90)
    assert ev == [(T0 + 30, DUE), (T0 + 33, qm.Viewed("sus")), (T0 + 34, DUE), (T0 + 38, DUE),
                  (T0 + 41, qm.Viewed("uns")), (T0 + 45, DUE), (T0 + 53, DUE), (T0 + 69, DUE), (T0 + 84, DUE)], ev


def test_from_uns_the_first_probes_go_in_steps_then_at_the_callers_interval():
    vt = M.seeing()
    ev = _ticks(vt, T0 + 16, T0 + 120)
    uns = next(t for t, s in ev if s == qm.Viewed("uns"))
    due = [t - uns for t, s in ev if s == DUE and t > uns]
    assert due[:5] == [4, 12, 28, 28 + T.probe_s, 28 + 2 * T.probe_s], due
    assert tuple(b - a for a, b in zip([0] + due, due[:3])) == T.uns_steps_s


def test_a_reply_to_a_resend_is_see_and_a_probe_at_once():
    vt = M.seeing()
    t = T0 + 30
    vt.probe_out(t, T.probe_s)
    vt.tick(t + 3)
    assert vt.tick(t + 4) == (DUE,)
    s = vt.probe_out(t + 4, T.probe_s)
    assert vt.reply_in(M.reply(s), t + 4.5) == (qm.Viewed("see"), DUE), "«да» узла ждёт плановой пробы"
    assert vt.probe_view() == "see" and vt.deadline(t + 4.5) == t + 4.5
    vt.probe_out(t + 4.5, T.probe_s)
    assert vt.tick(t + 5) == ()


def test_a_reply_between_misses_starts_the_three_misses_anew():
    vt = M.seeing()
    t = T0 + 30
    vt.probe_out(t, T.probe_s)
    vt.tick(t + 3)
    vt.probe_out(t + 4, T.probe_s)
    vt.tick(t + 7)
    M.answered(vt, t + 8)
    assert vt.view() == "see"
    ev = _by_deadline(vt, t + 8.1, t + 60)                 # подтверждающая проба уходит сразу и тоже пропадает
    views = [(at, s.view) for at, s in ev if isinstance(s, qm.Viewed)]
    assert [w for _, w in views] == ["sus", "uns"], views
    assert [at for at, _ in views] == pytest.approx([t + 8.1 + T.reply_s, t + 8.1 + T.detect_s]), views


@pytest.mark.parametrize("lazy", [False, True], ids=["побудкой", "тактом"])
@pytest.mark.parametrize("seed", range(30))
def test_uns_never_comes_sooner_than_detect_seconds_after_the_last_probe_sent_with_see(seed, lazy):
    """Случайные ответы, потери и отказы лидера; машину будят по срокам либо запоздалым тактом. Досылки несут
    `sus`: последняя проба с «вижу» ушла не позже чем за `detect_s` до «не вижу»."""
    assert _random_run(seed, lazy) >= 0


def test_the_random_runs_do_reach_uns():
    assert sum(_random_run(seed, lazy) for seed in range(5) for lazy in (False, True)) > 10


def _random_run(seed, lazy):
    rnd = random.Random(seed)
    vt = M.voter()
    now, see_out, up, replies, uns = T0, None, True, [], 0
    for _ in range(50_000):
        if now > T0 + 1500:
            return uns
        steps = []
        for _, s in sorted(r for r in replies if r[0] <= now):
            steps += vt.reply_in(M.reply(s), now)
        replies = [r for r in replies if r[0] > now]
        steps += vt.tick(now)
        if qm.Viewed("uns") in steps:
            uns += 1
            # сроки машина сверяет суммой «отправка + срок»; разность моментов бывает меньше на младший разряд
            assert see_out is None or now >= see_out + T.detect_s or now - see_out == pytest.approx(T.detect_s), \
                f"seed={seed}: «не вижу» через {now - see_out} с после пробы с «вижу»"
        if DUE in steps:
            if vt.probe_view() == "see":
                see_out = now
            s = vt.probe_out(now, rnd.uniform(0.6, 1.4) * T.probe_s)
            if rnd.random() < 0.1:
                up = not up
            if up and rnd.random() > 0.15:
                replies.append((now + rnd.uniform(0.05, 2.9), s))
        if lazy:
            now += rnd.uniform(0.2, T.tick_s)
        else:
            nxt = min([vt.deadline(now)] + [r[0] for r in replies])
            assert nxt > now, f"seed={seed}: срок не сдвинулся в {now - T0}"
            now = nxt
    raise AssertionError("прогон не кончается")


def test_no_reply_for_no_seconds_is_the_spare_way_to_uns():
    """Проб нет вовсе (сокет занят другим делом): пропусков не набрать, «не вижу» даёт запасной срок."""
    vt = M.seeing()
    last = T0 + 15.1
    assert vt.deadline(T0 + 16) == T0 + 30
    ev = _ticks(vt, T0 + 16, T0 + 200, step=0.1, probe=False)
    views = [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed)]
    assert [v for _, v in views] == ["uns"], views
    assert views[0][0] == pytest.approx(last + T.no_s, abs=0.11)


def test_a_voter_that_never_got_a_reply_turns_uns_after_no_seconds_from_start():
    vt = M.voter()
    ev = _ticks(vt, T0, T0 + 60)
    assert [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed)] == [(T0 + T.no_s, "uns")]
    late = M.voter()
    assert [(t, s.view) for t, s in _by_deadline(late, T0, T0 + 60) if isinstance(s, qm.Viewed)] == \
        [(T0 + T.no_s, "uns")], "без такта запасной срок не наступил"


def test_monotonic_zero_is_an_ordinary_moment_not_a_missing_mark():
    """Часы вправе идти с нуля: старт в момент 0.0 — такой же отсчёт молчания, слепота с момента 0.0 — слепота."""
    vt = api.voter("a", "a1", T)
    assert vt.deadline(0.0) is None, "до старта сроков нет"
    vt.start(0.0)
    assert vt.deadline(0.0) == 0.0
    vt.epoch_in(EPOCH)
    ev = _ticks(vt, 0.0, 60.0)
    assert [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed)] == [(float(T.no_s), "uns")]
    blind = api.voter("a", "a1", T)
    blind.start(0.0)
    blind.unsent(blind.probe_out(0.0, T.probe_s), 0.0)
    assert blind.blind_for(5.0) == 5.0


def test_see_from_uns_needs_two_replies_in_a_row():
    vt = _unseeing()
    M.answered(vt, T0 + 50)
    vt.probe_out(T0 + 60, T.probe_s)
    vt.tick(T0 + 64)
    assert _views(M.answered(vt, T0 + 70)) == [] and vt.view() == "uns", "ответы с пропуском засчитаны подряд"
    assert _views(M.answered(vt, T0 + 74)) == ["see"]


def test_the_second_reply_from_uns_or_new_asks_a_probe_at_once():
    """Пробы из «не вижу» идут с `uns`: «да» узла лидер получит только с новой пробой — она уходит сразу, а не шагом
    из «не вижу» (до 16 с)."""
    vt = _unseeing()
    M.answered(vt, T0 + 50)
    steps = M.answered(vt, T0 + 54)
    assert steps == (qm.Viewed("see"), DUE), steps
    assert vt.probe_view() == "see" and vt.deadline(T0 + 54.1) == T0 + 54.1
    new = M.voter()
    M.answered(new, T0)
    assert M.answered(new, T0 + 4) == (qm.Viewed("see"), DUE)


@pytest.mark.parametrize("gap", [8, 10, 12])
def test_a_short_break_returns_the_yes_before_the_leader_could_be_fenced(gap):
    """Связь пропала на 8–12 с сразу после плановой пробы с «вижу» (её «да» у лидера — до t + W): проба с «вижу»
    снова уходит раньше, чем у лидера выйдет срок лишения кворума после истечения прежнего «да» узла (самое раннее
    «да» — от пробы, ушедшей на самый длинный интервал раньше)."""
    vt = M.seeing()
    t, now, see_at = T0 + 30, T0 + 30, None
    for _ in range(1000):
        steps = vt.tick(now)
        if DUE in steps:
            w = vt.probe_view()
            s = vt.probe_out(now, T.probe_s)
            if now >= t + gap:                              # связь вернулась: ответ приходит
                vt.reply_in(M.reply(s), now + 0.1)
                if w == "see":
                    see_at = now
                    break
        now = min(vt.deadline(now + 0.1), now + 1.0) if vt.deadline(now + 0.1) > now + 0.1 else now + 0.1
    assert see_at is not None, "«вижу» не вернулось"
    last_yes_end = (t - T.fresh_s) + T.yes_window_s        # прежнее «да» узла у лидера истекает не раньше
    assert see_at < last_yes_end + T.down_s, f"обрыв {gap} с: «да» вернулось через {see_at - t} с"


def test_a_reply_to_an_unknown_probe_or_another_line_or_a_missed_probe_is_ignored():
    vt = M.seeing()
    s = vt.probe_out(T0 + 30, T.probe_s)
    assert vt.reply_in(M.reply(s + 99999), T0 + 30.5) == ()
    assert vt.reply_in(Reply("b", M.G, EPOCH, "lead", s, 1, 2), T0 + 30.5) == ()
    assert _views(vt.tick(T0 + 33)) == ["sus"], "чужой ответ принят за свой"
    assert vt.reply_in(M.reply(s), T0 + 33.5) == () and vt.view() == "sus"


def test_a_reply_with_a_greater_epoch_is_adopted_once_and_the_epoch_never_goes_back():
    vt = M.seeing()
    assert qm.Adopt(epoch=EPOCH + 1) in M.answered(vt, T0 + 30, e=EPOCH + 1)
    assert vt.epoch() == EPOCH + 1
    assert not [s for s in M.answered(vt, T0 + 45, e=EPOCH + 1) if isinstance(s, qm.Adopt)]
    M.answered(vt, T0 + 60, e=EPOCH - 1)
    assert vt.epoch() == EPOCH + 1


def test_epoch_in_only_grows():
    vt = M.voter()
    assert vt.epoch_in(EPOCH + 2) and vt.epoch() == EPOCH + 2
    assert not vt.epoch_in(EPOCH + 1) and vt.epoch() == EPOCH + 2


# ── слепота ──────────────────────────────────────────────────────────────────

def test_unsent_probe_is_my_blindness_not_the_leader_silence():
    """Проба не ушла из своего сокета — это не молчание лидера: ни подозрения, ни «не вижу» по такому нет."""
    vt = M.seeing()
    now = T0 + 30
    while now < T0 + 300:
        s = vt.probe_out(now, T.probe_s)
        vt.unsent(s, now)
        assert _views(vt.tick(now + T.reply_s + 1)) == [], f"слепота сокета сменила взгляд на {now - T0}"
        now += T.probe_s
    assert vt.view() == "see" and vt.blind_for(now) == now - (T0 + 30)


def test_blindness_ends_with_a_probe_that_left_and_silence_counts_from_it():
    vt = M.seeing()
    vt.unsent(vt.probe_out(T0 + 30, T.probe_s), T0 + 30)
    vt.unsent(vt.probe_out(T0 + 45, T.probe_s), T0 + 45)
    assert vt.deadline(T0 + 46) == T0 + 60, "неушедшая проба ждёт ответа"
    ev = _ticks(vt, T0 + 46, T0 + 59, probe=False)
    assert _views(s for _, s in ev) == [], "время слепоты сочтено молчанием лидера"
    M.answered(vt, T0 + 60)
    assert vt.blind_for(T0 + 61) == 0.0


# ── пауза ────────────────────────────────────────────────────────────────────

def test_a_pause_holds_uns_back_for_at_most_pause_seconds():
    vt = M.seeing()
    vt.pause(T0 + 20, 3600)
    assert vt.paused(T0 + 21)
    ev = _ticks(vt, T0 + 20, T0 + 400, probe=False)
    assert [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed) and s.view == "uns"] == \
        [(T0 + 20 + T.pause_s, "uns")]


def test_under_a_pause_neither_the_third_miss_nor_the_spare_term_is_uns():
    vt = M.seeing()
    vt.pause(T0 + 20, 100)
    ev = _by_deadline(vt, T0 + 20, T0 + 200)
    views = [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed)]
    assert views[0] == (T0 + 33, "sus") and [v for _, v in views] == ["sus", "uns"], views
    assert views[1][0] == T0 + 120, "«не вижу» не с концом паузы"


def test_a_reply_before_the_leader_stops_does_not_lift_the_pause():
    vt = M.seeing()
    vt.pause(T0 + 20, 100)
    M.answered(vt, T0 + 22)
    ev = _ticks(vt, T0 + 23, T0 + 200, probe=False)
    assert [t for t, s in ev if isinstance(s, qm.Viewed) and s.view == "uns"] == [T0 + 120]


def test_a_reply_after_a_long_silence_under_the_pause_lifts_it():
    vt = M.seeing()
    vt.pause(T0 + 20, 200)
    _ticks(vt, T0 + 20, T0 + 15.1 + T.no_s + 1, probe=False)
    assert vt.paused(T0 + 60) and vt.view() == "see"
    M.answered(vt, T0 + 60)
    assert not vt.paused(T0 + 61), "лидер замолк и вернулся, а пауза держится"


# ── обязательство «нет» ──────────────────────────────────────────────────────

def _unpledged(steps):
    return any(isinstance(s, qm.Unpledged) for s in steps)


def test_after_said_no_a_restored_see_goes_out_as_held():
    vt = _unseeing()
    assert vt.pledge() is None
    vt.said_no(T0 + 50)
    assert vt.pledge() == EPOCH and vt.probe_view() == "uns"
    M.answered(vt, T0 + 60)
    M.answered(vt, T0 + 64)
    assert vt.view() == "see" and vt.probe_view() == "held"


def test_a_new_no_starts_the_pledge_term_anew():
    vt = M.seeing()
    vt.said_no(T0 + 20)
    vt.said_no(T0 + 40)
    M.answered(vt, T0 + 45)
    M.answered(vt, T0 + 60)
    assert not _unpledged(vt.tick(T0 + 20 + T.pledge_s)), "срок идёт от первого «нет»"
    assert vt.tick(T0 + 40 + T.pledge_s - 0.1) == () and vt.probe_view() == "held"
    assert vt.tick(T0 + 40 + T.pledge_s) == (qm.Unpledged(), DUE), "срок вышел при «вижу» — проба сразу"
    assert vt.pledge() is None and vt.probe_view() == "see"


def test_the_pledge_end_is_a_deadline_and_without_see_it_asks_no_probe():
    vt = M.seeing()
    vt.said_no(T0 + 20)
    M.answered(vt, T0 + 45)
    assert vt.deadline(T0 + 46) == T0 + 20 + T.pledge_s
    un = _unseeing()
    un.said_no(T0 + 50)
    un.probe_out(T0 + 79, 100)
    un.reply_in(M.reply(0), T0 + 79.5)
    assert un.tick(T0 + 50 + T.pledge_s) == (qm.Unpledged(),)


def test_qrel_does_not_lift_the_pledge():
    vt = M.seeing()
    vt.said_no(T0 + 20)
    assert not vt.release(EPOCH) and not vt.release(EPOCH + 1) and not vt.rollback()
    assert vt.pledge() == EPOCH and vt.probe_view() == "held"
    vt.probe_out(T0 + 30, T.probe_s)
    vt.tick(T0 + 33)
    assert vt.view() == "sus" and vt.probe_view() == "held", "под обязательством `sus` ушёл как есть"


def test_a_restored_pledge_holds_the_full_term_from_the_restart():
    vt = M.voter()
    vt.pledge_restore(EPOCH, T0 + 5)
    assert vt.pledge() == EPOCH
    M.answered(vt, T0 + 6)
    M.answered(vt, T0 + 10)
    assert vt.view() == "see" and vt.probe_view() == "held"
    assert not _unpledged(vt.tick(T0 + 5 + T.pledge_s - 0.1))
    assert _unpledged(vt.tick(T0 + 5 + T.pledge_s)) and vt.pledge() is None


def test_an_epoch_raised_by_take_does_not_lift_the_pledge_a_fact_does():
    vt = _unseeing()
    vt.said_no(T0 + 50)
    assert vt.take(EPOCH, "vote", T0 + 51) == "ok" and vt.epoch() == EPOCH + 1
    assert not _unpledged(vt.tick(T0 + 52)) and vt.pledge() == EPOCH
    vt.said_no(T0 + 55)
    assert vt.pledge() == EPOCH, "«нет» после подтверждения — о лидере под прежней эпохой"
    vt.epoch_in(EPOCH + 1)
    assert vt.deadline(T0 + 56) == T0 + 56, "снятие обязательства ждёт своего срока"
    assert _unpledged(vt.tick(T0 + 56)) and vt.pledge() is None


def test_a_reply_with_a_greater_epoch_lifts_the_pledge_in_its_own_steps():
    vt = M.seeing()
    vt.said_no(T0 + 20)
    steps = M.answered(vt, T0 + 30, e=EPOCH + 1)
    assert steps == (qm.Adopt(EPOCH + 1), qm.Unpledged(), DUE), steps
    assert vt.probe_view() == "see"


def test_restart_keeps_the_epoch_and_the_pledge_and_does_nothing_to_a_seeing_voter():
    vt = _unseeing()
    vt.said_no(T0 + 50)
    assert vt.restart(T0 + 55) is True
    assert (vt.view(), vt.since(), vt.epoch(), vt.pledge()) == ("new", T0 + 55, EPOCH, EPOCH)
    assert DUE in vt.tick(T0 + 55)
    assert not _views(_ticks(vt, T0 + 56, T0 + 55 + T.no_s - 1, probe=False)), "молчание до факта сочтено"
    see = M.seeing()
    assert see.restart(T0 + 55) is False and see.view() == "see"


# ── «забираю» ────────────────────────────────────────────────────────────────

def test_take_by_votes_refuses_with_epoch_when_the_line_is_ahead():
    vt = _unseeing()
    vt.said_no(T0 + 50)
    assert vt.take(EPOCH - 1, "vote", T0 + 51) == "epoch", "эпоха по фактам больше e"
    vt.raise_to(EPOCH + 2)
    assert vt.take(EPOCH, "vote", T0 + 51) == "epoch", "известная эпоха больше e + 1"
    assert vt.epoch() == EPOCH + 2


def test_take_by_votes_refuses_with_seen_while_the_voter_sees():
    vt = M.seeing()
    assert vt.take(EPOCH, "vote", T0 + 20) == "seen"
    vt.said_no(T0 + 20)
    assert vt.take(EPOCH, "vote", T0 + 21) == "seen" and vt.epoch() == EPOCH


def test_take_by_votes_refuses_with_lapsed_without_a_live_pledge_under_that_epoch():
    vt = _unseeing()
    assert vt.take(EPOCH, "vote", T0 + 50) == "lapsed", "обязательства нет"
    vt.pledge_restore(EPOCH - 1, T0 + 50)
    assert vt.take(EPOCH, "vote", T0 + 51) == "lapsed", "обязательство под другой эпохой"
    vt.said_no(T0 + 52)
    assert vt.take(EPOCH, "vote", T0 + 52 + T.pledge_s) == "lapsed", "срок вышел, такт ещё не снял"
    assert vt.epoch() == EPOCH


def test_take_by_votes_raises_the_epoch_and_the_repeat_is_ok_whatever_comes_after():
    vt = _unseeing()
    vt.said_no(T0 + 50)
    assert vt.take(EPOCH, "vote", T0 + 51) == "ok" and vt.epoch() == EPOCH + 1
    assert vt.take(EPOCH, "vote", T0 + 52) == "ok"
    M.answered(vt, T0 + 60)
    M.answered(vt, T0 + 64)
    vt.tick(T0 + 50 + T.pledge_s)
    assert vt.view() == "see" and vt.pledge() is None
    assert vt.take(EPOCH, "vote", T0 + 90) == "ok", "повтор после подтверждения получил отказ"
    assert vt.epoch() == EPOCH + 1


def test_take_by_code_has_no_conditions():
    vt = M.seeing()
    assert vt.take(EPOCH, "code", T0 + 20) == "ok" and vt.epoch() == EPOCH + 1
    assert vt.take(EPOCH - 3, "code", T0 + 21) == "ok" and vt.epoch() == EPOCH + 1, "эпоха пошла назад"


def test_rel_rolls_back_only_the_epoch_raised_without_a_fact():
    vt = _unseeing()
    vt.said_no(T0 + 50)
    vt.take(EPOCH, "vote", T0 + 51)
    assert not vt.release(EPOCH + 1) and vt.epoch() == EPOCH + 1, "qrel другой эпохи"
    assert vt.release(EPOCH) and vt.epoch() == EPOCH
    assert not vt.release(EPOCH), "повторный qrel что-то снял"
    assert vt.pledge() == EPOCH


def test_a_fact_epoch_is_not_rolled_back():
    vt = M.seeing()
    vt.take(EPOCH, "code", T0 + 20)
    vt.epoch_in(EPOCH + 1)                         # факт: эпоха пришла от ответчика / qstate
    assert not vt.release(EPOCH) and not vt.rollback()
    assert vt.epoch() == EPOCH + 1, "снята эпоха, известная фактом"


def test_raise_to_is_not_a_fact_and_rollback_returns_to_the_fact():
    vt = M.seeing()
    vt.raise_to(EPOCH + 3)
    assert vt.epoch() == EPOCH + 3
    vt.raise_to(EPOCH + 1)
    assert vt.epoch() == EPOCH + 3
    assert vt.rollback() and vt.epoch() == EPOCH and not vt.rollback()


def test_last_reply_and_info_are_kept():
    vt = M.voter()
    s = vt.probe_out(T0, T.probe_s)
    assert vt.last() is None and vt.info() is None
    r = M.reply(s)
    vt.reply_in(r, T0 + 0.1)
    assert vt.last() == r and vt.info() == r.i
