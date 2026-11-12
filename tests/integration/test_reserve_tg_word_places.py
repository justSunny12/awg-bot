"""Пять мест переезда, где основа решает, чей канал Telegram, по запомненному слову
(`rsv_poll`, его пишет управление опросом): шаг после передачи бота, такт дома, роль эпохи,
такт «пользователи у резерва», надзор записи. Одна таблица слов — одни решения во всех
пяти местах; таблица снята на коде до переноса решения в модуль канала и после переноса
не меняется.

Слова: отметки нет; «отвечаю я»; «вебхук у второй стороны» по 409 и по getWebhookInfo;
своя отметка «передал» и отметка «у второй стороны» без причины (их пишет основа сама, не
Telegram); испорченная запись. Моменты: до, ровно в и после момента отсчёта.

Цена ошибки: своя отметка «передал», принятая за слово Telegram, — основа уходит в away
без факта и молчит, а бот на резерве не поставил вебхук; «Telegram не ответил», принятое
за «вебхука нет», — переезд срывается, когда пользователи уже у резерва; слово прошлого
эпизода, принятое за нынешнее, — роль эпохи следует за гостем, которого нет.
"""
from __future__ import annotations

import pytest

from awgbot.domain.services.reserve import outbound
from awgbot.util import dnsapi

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

R = "2026-03-01T10:00:00+03:00"                  # момент отсчёта
BEFORE = "2026-03-01T09:59:00+03:00"
AFTER = "2026-03-01T10:00:30+03:00"
T = 1000.0                                       # тот же момент долями секунды


def _word(kind: str, when: str) -> dict:
    """Запомненное слово `kind` в момент `when` (before | at | after)."""
    since = {"before": BEFORE, "at": R, "after": AFTER}[when]
    at_ts = {"before": T - 1, "at": T, "after": T + 1}[when]
    if kind == "none":
        return {}
    if kind == "junk":
        return {"state": "other", "since": since, "at_ts": at_ts}
    state, why = {"mine": ("mine", ""), "webhook": ("away", "webhook"), "webhook_info": ("away", "webhook_info"),
                  "released": ("away", "released"), "bare": ("away", "")}[kind]
    return {"state": state, "why": why, "since": since, "at_ts": at_ts, "url": ""}


KINDS = ("none", "mine", "webhook", "webhook_info", "released", "bare", "junk")
WHENS = ("before", "at", "after")
AWAY = {"webhook", "webhook_info", "released", "bare"}           # право отвечать — у второй стороны
TOLD = {"webhook", "webhook_info"}                                # это сказал Telegram


def _put(svc, kind: str, when: str) -> None:
    svc.rsv_put("rsv_poll", _word(kind, when) or None)


# ── шаг после передачи бота ─────────────────────────────────────────────────

def _released(mv, monkeypatch, *, woken: int, expired: bool) -> list:
    svc = mv.svc
    rm.to_step(svc, "released")
    svc.rsv_update("rsv_out", released_at=R, poll_woken=woken)
    if expired:
        mv.clock.advance(outbound.RELEASED_WAIT_S + 1)
    fails: list = []
    real = svc._move_fail

    def spy(why, *a, **kw):
        fails.append(why)
        return real(why, *a, **kw)
    monkeypatch.setattr(svc, "_move_fail", spy)
    return fails


def _outcome(svc, acts, fails) -> str:
    if svc.reserve_out() == "away":
        return "away"
    if svc.reserve_out() == "home":
        return f"fail:{len(fails)}"
    return "wake" if acts == [("wake_poll",)] else ("wait" if acts == [] else repr(acts))


@pytest.mark.parametrize("when", WHENS)
@pytest.mark.parametrize("kind", KINDS)
def test_after_the_first_wake_only_a_fresh_word_of_telegram_decides(mv, monkeypatch, kind, when):
    """Разбужен, срок шага не вышел: решает только слово Telegram не раньше передачи."""
    fails = _released(mv, monkeypatch, woken=1, expired=False)
    _put(mv.svc, kind, when)
    acts = mv.svc.reserve_out_tick()
    fresh = when in ("at", "after")
    want = "away" if fresh and kind in TOLD else "fail:1" if fresh and kind == "mine" else "wait"
    assert _outcome(mv.svc, acts, fails) == want, acts


@pytest.mark.parametrize("when", WHENS)
@pytest.mark.parametrize("kind", KINDS)
def test_before_the_first_wake_the_deadline_wakes_the_poll_unless_telegram_has_spoken(mv, monkeypatch, kind, when):
    fails = _released(mv, monkeypatch, woken=0, expired=True)
    _put(mv.svc, kind, when)
    acts = mv.svc.reserve_out_tick()
    fresh = when in ("at", "after")
    want = "away" if fresh and kind in TOLD else "fail:1" if fresh and kind == "mine" else "wake"
    assert _outcome(mv.svc, acts, fails) == want, acts


@pytest.mark.parametrize("when", WHENS)
@pytest.mark.parametrize("kind", KINDS)
def test_after_three_wakes_silence_is_its_own_failure_not_no_webhook(mv, monkeypatch, kind, when):
    """Трижды разбужен, слова нет: срыв со своей причиной — не та, что у «вебхука нет»."""
    fails = _released(mv, monkeypatch, woken=3, expired=True)
    _put(mv.svc, kind, when)
    acts = mv.svc.reserve_out_tick()
    fresh = when in ("at", "after")
    want = "away" if fresh and kind in TOLD else "fail:1"
    assert _outcome(mv.svc, acts, fails) == want, acts
    if want == "fail:1":
        mv.svc.rsv_put("rsv_poll", None)
        no_hook = _released(mv, monkeypatch, woken=1, expired=False)
        _put(mv.svc, "mine", "after")
        mv.svc.reserve_out_tick()
        silent_is_no_hook = fails[0] == no_hook[0]
        assert silent_is_no_hook is (fresh and kind == "mine"), (fails, no_hook)


# ── роль эпохи: слово «у второй стороны» после перехода ─────────────────────

@pytest.mark.parametrize("ts", [True, False], ids=["at_ts", "since"])
@pytest.mark.parametrize("when", WHENS)
@pytest.mark.parametrize("kind", KINDS)
def test_the_epoch_role_reads_away_said_strictly_after_the_move(mv, kind, when, ts):
    svc = mv.svc
    _put(svc, kind, when)
    out = {"since": R, "at_ts": T} if ts else {"since": R}
    assert svc._webhook_says_away(out) is (kind in AWAY and when == "after")


@pytest.mark.parametrize("kind", ["webhook", "released", "mine"])
def test_the_epoch_role_prefers_the_fractions_of_a_second_when_both_have_them(mv, kind):
    svc = mv.svc
    word = {**_word(kind, "before"), "at_ts": T + 0.5}                # строкой раньше, долями позже
    svc.rsv_put("rsv_poll", word)
    assert svc._webhook_says_away({"since": R, "at_ts": T}) is (kind in AWAY)
    assert svc._webhook_says_away({"since": R}) is False


# ── дом и away: зависший вебхук — только при праве у второй стороны ─────────

@pytest.mark.parametrize("when", WHENS)
@pytest.mark.parametrize("kind", KINDS)
def test_home_takes_a_stuck_webhook_back_only_while_the_right_is_away(mv, monkeypatch, kind, when):
    svc = mv.svc
    monkeypatch.setattr(svc, "_webhook_stuck", lambda out, now: True)
    _put(svc, kind, when)
    acts = svc._tick_home(svc.rsv_get("rsv_out"))
    assert (("take_home",) in acts) is (kind in AWAY), acts


@pytest.mark.parametrize("when", WHENS)
@pytest.mark.parametrize("kind", KINDS)
def test_away_takes_a_stuck_webhook_back_only_while_the_right_is_away(mv, monkeypatch, kind, when):
    svc = mv.svc
    rm.go_away(svc)
    monkeypatch.setattr(svc, "_webhook_stuck", lambda out, now: True)
    _put(svc, kind, when)
    acts = svc._tick_away(svc.rsv_get("rsv_out"))
    assert (("take_home",) in acts) is (kind in AWAY), acts


# ── надзор записи молчит, пока право у второй стороны ───────────────────────

@pytest.mark.parametrize("when", WHENS)
@pytest.mark.parametrize("kind", KINDS)
def test_the_record_watch_stays_silent_while_the_right_is_away(mv, monkeypatch, kind, when):
    svc = mv.svc
    reads: list = []
    real = dnsapi.read_authoritative_ttl

    def read(name):
        reads.append(name)
        return real(name)
    monkeypatch.setattr(dnsapi, "read_authoritative_ttl", read)
    _put(svc, kind, when)
    assert svc.reserve_dns_name(), "условие: запись названа"
    svc.reserve_record_watch_tick()
    assert bool(reads) is (kind not in AWAY), reads
