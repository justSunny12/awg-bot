"""notices.py — часть пакета admin (см. __init__): уведомления пользователю о правках
администратора и админу — имена профилей ссылками."""

from __future__ import annotations

from awgbot.util import timeutil
from awgbot.render import device as _device, profile as _profile, subscription as _subscription
from ..fmt import _e, profile_link


# ─────────────────────────────────────────────────────────────────────────────
# Уведомления (тексты) — имена профилей ссылками
# ─────────────────────────────────────────────────────────────────────────────

_slots_phrase = _device.slots_phrase
reassign_donor_notice = _device.reassign_donor_notice
reassign_recipient_notice = _device.reassign_recipient_notice
reassign_recipient_notice_with_slot = _device.reassign_recipient_notice_with_slot


def activated_admin_notice(client_or_name, who: str, bot_username: str = "") -> str:
    """«🎉 [Ксюша]: доступ активирован (@handle)»; имя строкой — без ссылки."""
    name = (profile_link(client_or_name, bot_username) if hasattr(client_or_name, "id")
            else _e(str(client_or_name)))
    return _profile.activated_admin_notice(name, who)


# ── пользователю о правке условий администратором (с тумблером «Уведомить») ──────

def traffic_limit_changed_notice(old_b: int, new_b: int) -> str:
    """«Лимит трафика изменён: ∞ → 100 ГБ в месяц»."""
    return _profile.traffic_limit_changed_notice(old_b, new_b)


def period_changed_notice(end) -> str:
    """«Срок подписки изменён: до 15.10.27» / «… бессрочно»."""
    return _profile.period_changed_notice(timeutil.fmt_end_ui(end) if end else None)


def pause_lifted_notice(new_end) -> str:
    """«▶️ Пауза снята администратором — подписка до 15.09.27»."""
    return _subscription.pause_lifted_notice(timeutil.fmt_end_ui(new_end) if new_end else None)
