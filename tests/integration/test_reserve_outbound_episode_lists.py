"""Перечни полей эпизода «мои пользователи» на стороне основы (agent/reserve/move/outbound_episode.py)
и переходы, которые их сбрасывают: начало переезда, каждый вход в отъезд, начало возврата, пути домой.

Сторож: поле, которое код пишет в `rsv_out`, — в перечне сброса или в закрытом перечне «живёт между
эпизодами» с причиной. Новое поле без места в перечне второй эпизод прочёл бы как своё.

Цена ошибки: поле прошлого переезда или возврата, не сброшенное к следующему, следующий читает как
своё — основа навсегда дома при пользователях у резерва, второй отъезд уходит домой «остатком»
первого, автовозврат и уведомления администратору молчат.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.reserve.move import outbound_episode as episode
from awgbot.util import timeutil

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._episode_fields import written
from tests.integration.test_reserve_force_home import gone
from tests.integration.test_reserve_return import away

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["gone", "away"]

RESETS = {"MOVE_START": episode.MOVE_START, "AWAY_ENTRY": episode.AWAY_ENTRY, "RETURN_START": episode.RETURN_START,
          "RETURN_END": episode.RETURN_END, "HOME": episode.HOME}
SETTERS = ("reserve_set_out", "_out_step", "_out_step_cas", "_out_cas")


def _stale_value(reset: object) -> object:
    """Значение, которое оставил бы прошлый эпизод: не пустое и не то, что ставит переход сам."""
    if reset is False:
        return True
    if isinstance(reset, (int, float)) and not isinstance(reset, bool):
        return 12345.0
    if isinstance(reset, str):
        return "DUMMY"
    if isinstance(reset, dict):
        return {"DUMMY": 1}
    return [1, 2]                                         # None и пустой перечень


def _stale(svc, *lists: dict, skip: tuple[str, ...] = ()) -> dict:
    fields = {k: _stale_value(v) for lst in lists for k, v in lst.items() if k not in skip}
    svc.rsv_update("rsv_out", **fields)
    return fields


def _left(svc, stale: dict) -> dict:
    out = svc.rsv_get("rsv_out")
    return {k: out.get(k) for k in stale if out.get(k) == stale[k]}


def _ago(minutes: float) -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), -minutes * 60))


# ── перечни ──────────────────────────────────────────────────────────────────

def test_every_field_the_primary_writes_about_its_episode_has_a_place_in_a_list():
    root = Path(episode.__file__).resolve().parents[4]
    found = written((root / "awgbot").rglob("*.py"), "rsv_out", SETTERS, root)
    placed = set(episode.BETWEEN).union(*(set(v) for v in RESETS.values()))
    loose = {k: at for k, at in found.items() if k not in placed}
    assert loose == {}, f"поля эпизода основы вне перечней сброса и «между эпизодами»: {loose}"


def test_a_reset_list_resets_and_a_field_between_episodes_is_not_reset():
    for name, lst in RESETS.items():
        assert all(not v for v in lst.values()), f"{name}: значение сброса не пустое — это уже не сброс"
    reset = set().union(*(set(v) for v in RESETS.values()))
    assert reset & set(episode.BETWEEN) == set(), "поле и сбрасывается, и «живёт между эпизодами»"
    assert all(why.strip() for why in episode.BETWEEN.values()), "поле между эпизодами без причины"


# ── начало переезда ──────────────────────────────────────────────────────────

def test_the_move_start_leaves_no_field_of_the_previous_episode(mv):
    svc = mv.svc
    stale = _stale(svc, episode.MOVE_START)
    svc.reserve_move_start()
    assert svc.reserve_out() == "leaving"
    assert _left(svc, stale) == {}, "новый переезд унаследовал поля прошлого эпизода"


# ── каждый вход в отъезд ─────────────────────────────────────────────────────

def _by_taken(w) -> None:
    rm.to_step(w.svc, "released")
    w.svc.reserve_taken_in()


def _by_word(w) -> None:
    w.svc.reserve_set_poll("away", why="webhook")         # Telegram: вебхук у резерва — после передачи бота


def _by_forced(w) -> None:
    w.svc._leaving_to_away_forced(w.svc.rsv_get("rsv_out"), "up")


def _past_me(w) -> None:
    out = w.svc.rsv_get("rsv_out")
    w.svc.rsv_update("rsv_out", at_ts=float(out.get("at_ts") or 0) - 1, since=_ago(1))   # переход домой — раньше st
    rm.st_in(w.svc, **{"in": "serving", "in_by": "code"})
    w.svc.reserve_out_tick()


def _prep_word(w) -> None:
    rm.to_step(w.svc, "released")
    w.svc._out_step("released", 300, released_at=_ago(1), poll_woken=1)


ENTRIES = {"taken": (lambda w: None, _by_taken), "word": (_prep_word, lambda w: (_by_word(w), w.svc.reserve_out_tick())),
           "forced": (lambda w: rm.to_step(w.svc, "up"), _by_forced), "past_me": (lambda w: None, _past_me)}


@pytest.mark.parametrize("how", list(ENTRIES))
def test_every_entry_into_the_away_starts_its_fields_anew(mv, how):
    prep, enter = ENTRIES[how]
    svc = mv.svc
    svc._lv.state = "ok"
    prep(mv)
    stale = _stale(svc, episode.AWAY_ENTRY)
    enter(mv)
    assert svc.reserve_out() == "away", "подготовка: отъезд не наступил"
    out = svc.rsv_get("rsv_out")
    left = _left(svc, stale)
    if how == "past_me":
        assert out.get("by") == "share" and out.get("home_since"), "вход «мимо меня» не поставил свой признак"
    assert left == {}, f"отъезд унаследовал поля прошлого: {left}"


# ── начало возврата ──────────────────────────────────────────────────────────

def test_the_return_start_leaves_no_field_of_the_previous_return(away):
    svc = away.svc
    stale = _stale(svc, episode.RETURN_START)
    svc.reserve_return_start("button")
    assert svc.reserve_out() == "returning" and _left(svc, stale) == {}


def test_the_return_after_the_lever_leaves_no_field_of_the_previous_return(gone):
    from tests.integration.test_reserve_force_home import _forced_home
    svc = gone.svc
    _forced_home(gone)
    stale = _stale(svc, episode.RETURN_START)
    rm.st_in(svc, **{"in": "serving"})                    # резерв вышел на связь и несёт мой бот
    svc._lv.state = "ok"
    svc.reserve_out_tick()
    assert svc.reserve_out() == "returning" and _left(svc, stale) == {}


# ── пути домой ───────────────────────────────────────────────────────────────

def _return_done(w) -> None:
    w.svc.reserve_set_out("returning", kind="button", step="relay")
    w.svc._return_done([])


def _forced_no_merge(w) -> None:
    w.svc._forced_no_merge()


def _stuck_home(w) -> None:
    w.svc.reserve_stuck_home()


def _move_fail(w) -> None:
    rm.to_step(w.svc, "pkg")
    w.svc._move_fail("DUMMY-reason")


HOMES = {"return_done": _return_done, "no_merge": _forced_no_merge, "stuck": _stuck_home, "move_fail": _move_fail}


@pytest.mark.parametrize("how", list(HOMES))
def test_every_way_home_ends_the_away_and_the_return(away, how):
    svc = away.svc
    stale = _stale(svc, episode.HOME, episode.RETURN_END)
    HOMES[how](away)
    assert svc.reserve_out() == "home" and not svc.rsv_get("rsv_out").get("await_merge")
    assert _left(svc, stale) == {}, "дома остались поля отъезда и возврата"


def test_the_way_home_by_the_lever_keeps_the_return_it_is_part_of(gone):
    """Рычаг «вернуть без резерва» — дом с ожиданием слияния: отъезд кончился, а возврат ещё идёт —
    его причина и ошибка слияния остаются до его конца."""
    svc = gone.svc
    svc.reserve_force_home()
    stale = _stale(svc, episode.HOME, episode.RETURN_END)
    svc.reserve_stuck_home()
    out = svc.rsv_get("rsv_out")
    assert svc.reserve_out() == "home" and out.get("await_merge") is True
    assert _left(svc, {k: stale[k] for k in episode.HOME}) == {}
    assert {k: out.get(k) for k in episode.RETURN_END} == {k: stale[k] for k in episode.RETURN_END}


def test_a_reserve_lost_again_before_its_replica_sends_home_without_the_away_fields(gone):
    """Возврат после рычага: резерв снова пропал до реплики — назад к ожиданию дома; отъезд кончился."""
    from tests.integration.test_reserve_force_home import _forced_home
    svc = gone.svc
    _forced_home(gone)
    rm.st_in(svc, **{"in": "serving"})
    svc._lv.state = "ok"
    svc.reserve_out_tick()
    assert svc.reserve_out() == "returning" and svc.rsv_get("rsv_out")["return_why"] == "force"
    stale = _stale(svc, episode.HOME)
    svc.rsv_update("rsv_peer_state", session=False)
    svc.reserve_out_tick()
    out = svc.rsv_get("rsv_out")
    assert svc.reserve_out() == "home" and out.get("await_merge") is True and out.get("return_why") == "force"
    assert _left(svc, stale) == {}
