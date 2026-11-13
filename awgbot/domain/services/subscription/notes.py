"""notes.py — ответы модуля подписок прежними типами и прежние функции слов.

О фактах («кому и о чём») модуль подписок агента говорит сам — событиями; здесь —
перевод его ответов в прежние типы (счёт приостановки, конец периода) и прежние
функции слов уведомлений, с которыми сверяются шаблоны событий.
"""
from __future__ import annotations

from awgbot.util import timeutil
from awgbot.render import subscription as _render
from awgbot.domain.services.types import PauseCredit
from awgbot.domain.notices.subscription import pause_credit_line


_TXT_EXTENDED = _render.TXT_EXTENDED
_TXT_EXTENDED_FOREVER = _render.TXT_EXTENDED_FOREVER


# ── Тексты приостановки подписки (слова — render/subscription) ───────────────

def _pause_auto_ended_client(actual_days: int, new_end) -> str:
    return _render.pause_auto_ended_client(actual_days, timeutil.fmt_end_ui(new_end))


_pause_friend_started = _render.pause_friend_started
_pause_friend_ended = _render.pause_friend_ended
_pause_by_code_client = _render.pause_by_code_client


# ── перевод ──────────────────────────────────────────────────────────────────

def credit_of(c) -> PauseCredit | None:
    """Счёт приостановки ответа модуля — прежним типом."""
    return None if c is None else PauseCredit(c.kind, c.before, c.after, c.cap, c.reason)


def end_of(moment):
    """Момент ответа модуля — датой в поясе показа; без срока — `None`."""
    return timeutil.parse_iso(moment) if moment else None


def _extended(t) -> str:
    end = end_of(t.end)
    line = pause_credit_line(credit_of(t.credit))      # что стало со счётом приостановки
    return _render.extended_text(None if end is None else timeutil.fmt_end_ui(end), line)
