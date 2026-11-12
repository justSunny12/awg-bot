"""subscription.py — часть пакета notices (см. __init__): строка о днях паузы
в уведомлении о продлении подписки (её же показывает экран продления)."""

from __future__ import annotations

from awgbot.common import settings
from awgbot.render import subscription as _render

_pause_kind_ru = _render.pause_kind_ru


def pause_credit_line(pc) -> str:
    if pc is None or pc.kind not in ("year", "month"):
        return ""
    # полный размер начисления нужен только строке «начислено» — настройку читаем лишь тогда
    full = 0 if pc.reason in ("expired", "grace", "cap") else (
        settings.get_int("pause.pause_max_total_days", 28) if pc.kind == "year"
        else settings.get_int("pause.monthly_pause_days", 2))
    return _render.credit_line(pc.kind, pc.reason, pc.before, pc.after, pc.cap, full)
