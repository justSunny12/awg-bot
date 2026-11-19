"""Машина голосующего (`agent/quorum`, `voter()`): взгляд по ответам на пробы, досылки, «не вижу», слепота
своего сокета, обязательство «нет», известная эпоха, пауза лидера.

Цена ошибки: взгляд, не переходящий в `sus` при пропавшем ответе, — пробы с «вижу» держат лидера, которого
голосующий уже не видит, и тот же голос уходит кандидату «нет» (голос дважды); «вижу» по одному случайному
ответу — дребезг; своя слепота, принятая за молчание лидера, — ложное «не вижу» и переезд; обязательство,
которое снимает чужое слово или не снимает своё, — лидер возвращается к записи при живом новом держателе или
шлюз навсегда не даёт ему «да»; пауза, снятая ответом до остановки, — переезд посреди планового обновления.
"""
from __future__ import annotations

import pytest

from awgbot.agent.quorum import api
from awgbot.agent.quorum import model as qm
from awgbot.agent.wire.quorum.probe import Reply
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import EPOCH, T, T0


def _views(steps):
    return [s.view for s in steps if isinstance(s, qm.Viewed)]


def _ticks(vt, start, end, step=1.0, probe=True):
    out, now = [], start
    while now <= end:
        steps = vt.tick(now)
        out += [(now, s) for s in steps]
        if probe and any(isinstance(s, qm.ProbeDue) for s in steps):
            vt.probe_out(now, T.probe_s)
        now += step
    return out


def test_new_voter_view_is_new_and_due_a_probe():
    vt = M.voter()
    assert vt.view() == "new" and vt.probe_view() == "new"
    assert qm.ProbeDue() in vt.tick(T0)


def test_see_from_new_needs_two_replies():
    vt = M.voter()
    assert _views(M.answered(vt, T0)) == [] and vt.view() == "new", "«вижу» по одному ответу"
    assert _views(M.answered(vt, T0 + 15)) == ["see"]
    assert vt.probe_view() == "see"


def test_a_lost_reply_makes_sus_and_a_resend():
    vt = M.seeing()
    vt.probe_out(T0 + 30, T.probe_s)
    assert _views(vt.tick(T0 + 30 + T.reply_s - 1)) == []
    assert _views(vt.tick(T0 + 30 + T.reply_s)) == ["sus"]
    assert vt.probe_view() == "sus"
    due = [t for t, s in _ticks(vt, T0 + 34, T0 + 40, probe=False) if isinstance(s, qm.ProbeDue)]
    assert due and due[0] == pytest.approx(T0 + 30 + T.reply_s + T.resend_s, abs=1), "досылка не через resend_s"


def test_sus_back_to_see_with_one_reply():
    vt = M.seeing()
    vt.probe_out(T0 + 30, T.probe_s)
    vt.tick(T0 + 33)
    assert _views(M.answered(vt, T0 + 38)) == ["see"]


def test_no_reply_for_no_seconds_is_uns_once():
    vt = M.seeing()
    last = T0 + 15.1
    ev = _ticks(vt, T0 + 16, T0 + 200)
    views = [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed)]
    assert [v for _, v in views] == ["sus", "uns"], views
    assert views[1][0] == pytest.approx(last + T.no_s, abs=1)


def test_a_voter_that_never_got_a_reply_turns_uns_after_no_seconds_from_start():
    vt = M.voter()
    ev = _ticks(vt, T0, T0 + 60)
    assert [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed)] == [(T0 + T.no_s, "uns")]


def test_monotonic_zero_is_an_ordinary_moment_not_a_missing_mark():
    """Часы вправе идти с нуля: старт в момент 0.0 — такой же отсчёт молчания, слепота с момента 0.0 — слепота."""
    vt = api.voter("a", "a1", T)
    vt.start(0.0)
    vt.epoch_in(EPOCH)
    ev = _ticks(vt, 0.0, 60.0)
    assert [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed)] == [(float(T.no_s), "uns")]
    blind = api.voter("a", "a1", T)
    blind.start(0.0)
    blind.unsent(blind.probe_out(0.0, T.probe_s), 0.0)
    assert blind.blind_for(5.0) == 5.0


def test_see_from_uns_needs_two_replies_in_a_row():
    vt = M.voter()
    _ticks(vt, T0, T0 + 49, probe=False)
    assert vt.view() == "uns"
    M.answered(vt, T0 + 50)
    vt.probe_out(T0 + 60, T.probe_s)
    vt.tick(T0 + 64)
    assert _views(M.answered(vt, T0 + 70)) == [] and vt.view() == "uns", "ответы с пропуском засчитаны подряд"


def test_a_reply_to_an_unknown_probe_or_another_line_is_ignored():
    vt = M.seeing()
    s = vt.probe_out(T0 + 30, T.probe_s)
    assert vt.reply_in(M.reply(s + 99999), T0 + 30.5) == ()
    assert vt.reply_in(Reply("b", M.G, EPOCH, "lead", s, 1, 2), T0 + 30.5) == ()
    assert _views(vt.tick(T0 + 33)) == ["sus"], "чужой ответ принят за свой"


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


def test_unsent_probe_is_my_blindness_not_the_leader_silence():
    """Проба не ушла из своего сокета — это не молчание лидера: «не вижу» по такому не уходит."""
    vt = M.seeing()
    now = T0 + 30
    while now < T0 + 300:
        s = vt.probe_out(now, T.probe_s)
        vt.unsent(s, now)
        assert "uns" not in _views(vt.tick(now + T.reply_s + 1)), f"слепота сокета дала «не вижу» на {now - T0}"
        now += T.probe_s
    assert vt.blind_for(now) > 0


# ── пауза ────────────────────────────────────────────────────────────────────

def test_a_pause_holds_uns_back_for_at_most_pause_seconds():
    vt = M.seeing()
    vt.pause(T0 + 20, 3600)
    assert vt.paused(T0 + 21)
    ev = _ticks(vt, T0 + 20, T0 + 400, probe=False)
    assert [(t, s.view) for t, s in ev if isinstance(s, qm.Viewed) and s.view == "uns"] == \
        [(T0 + 20 + T.pause_s, "uns")]


def test_a_reply_before_the_leader_stops_does_not_lift_the_pause():
    vt = M.seeing()
    vt.pause(T0 + 20, 100)
    M.answered(vt, T0 + 22)
    ev = _ticks(vt, T0 + 23, T0 + 200, probe=False)
    assert [t for t, s in ev if isinstance(s, qm.Viewed) and s.view == "uns"] == [T0 + 120]


# ── обязательство «нет» ──────────────────────────────────────────────────────

def _unseeing():
    vt = M.voter()
    _ticks(vt, T0, T0 + 49, probe=False)
    assert vt.view() == "uns"
    return vt


def test_after_said_no_a_restored_see_goes_out_as_held():
    vt = _unseeing()
    vt.said_no(T0 + 50)
    M.answered(vt, T0 + 60)
    M.answered(vt, T0 + 75)
    assert vt.view() == "see" and vt.probe_view() == "held"


def test_release_of_another_epoch_does_not_lift_the_pledge():
    vt = M.seeing()
    vt.said_no(T0 + 20)
    assert not vt.release(EPOCH + 1) and vt.probe_view() == "held"
    assert vt.release(EPOCH) and vt.probe_view() == "see"
    assert not vt.release(EPOCH), "повторный qrel что-то снял"


def test_the_pledge_expires_after_pledge_seconds():
    vt = M.seeing()
    vt.said_no(T0 + 20)
    ev = _ticks(vt, T0 + 21, T0 + 20 + T.pledge_s + 5, step=5)
    assert any(isinstance(s, qm.Unpledged) for _, s in ev), "обязательство «нет» держится дольше срока"
    assert vt.probe_view() != "held"


def test_take_raises_the_epoch_not_as_a_fact_and_rel_rolls_it_back():
    vt = M.seeing()
    assert vt.take(EPOCH)
    assert vt.epoch() == EPOCH + 1, "qtake поднимает известную эпоху"
    vt.release(EPOCH)
    assert vt.epoch() == EPOCH, "qrel не откатил эпоху, поднятую словом кандидата"


def test_a_fact_epoch_is_not_rolled_back_by_rel():
    vt = M.seeing()
    vt.take(EPOCH)
    vt.epoch_in(EPOCH + 1)                         # факт: эпоха пришла от ответчика / qstate
    vt.release(EPOCH)
    assert vt.epoch() == EPOCH + 1, "qrel снял эпоху, известную фактом"


def test_raise_to_and_restart():
    vt = M.seeing()
    vt.raise_to(EPOCH + 3)
    assert vt.epoch() >= EPOCH + 3
    assert isinstance(vt.restart(T0 + 100), bool)
    assert vt.since() >= 0


def test_last_reply_and_info_are_kept():
    vt = M.voter()
    s = vt.probe_out(T0, T.probe_s)
    assert vt.last() is None
    r = M.reply(s)
    vt.reply_in(r, T0 + 0.1)
    assert vt.last() == r and vt.info() == r.i
