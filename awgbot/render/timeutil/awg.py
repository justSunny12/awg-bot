"""awg.py — часть пакета timeutil (см. __init__): хендшейк (unix-время) →
«последнее подключение», время старта сервиса, аптайм.

На связи ли устройство, здесь не решается: порог — настройка установки, правило — у
агента (модуль трафика, поле чтения `online`). Форматтеру ответ приходит аргументом."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from awgbot.render import timeutil as pkg        # подменяемое тестами — через пакет


def fmt_handshake(unix_ts: Optional[int], *, online: bool) -> str:
    """unix → «15.09 12:00 (UTC+5)» (fmt_dt_ui: год — только не текущий, метка
    пояса). None/0 → «никогда». Устройство сейчас на связи (`online` — ответ
    агента) → «только что»: точный таймстамп для живого подключения — шум, WG
    обновляет его каждые ~2 мин."""
    if not unix_ts:
        return "никогда"
    if online:
        return "только что"
    return pkg.fmt_dt_ui(datetime.fromtimestamp(unix_ts, tz=timezone.utc))


def parse_started_at(s: str) -> Optional[datetime]:
    """Время старта в ISO с суффиксом Z (напр. '2026-07-05T10:39:22.158372221Z') → aware datetime.
    Обрезает наносекунды до микросекунд (fromisoformat не ест 9 знаков)."""
    if not s or s.startswith("0001"):        # 0001-01-01 = «не запускался»
        return None
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    if "." in s:
        head, frac = s.split(".", 1)
        tzpart = ""
        for sep in ("+", "-"):
            if sep in frac:
                idx = frac.index(sep)
                tzpart = frac[idx:]
                frac = frac[:idx]
                break
        frac = frac[:6]
        s = f"{head}.{frac}{tzpart}"
    try:
        return datetime.fromisoformat(s).astimezone(pkg.TZ)
    except ValueError:
        return None


def fmt_uptime(started: Optional[datetime]) -> str:
    """Аптайм от started до сейчас: «5 дней 3 часа» (дни+часы)."""
    if started is None:
        return "?"
    return pkg.fmt_remaining_short(int(pkg.elapsed(started)))
