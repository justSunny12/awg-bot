"""blocks.py — причины закрытия профиля и устройства словами и подписи кнопки блокировки.

Причины приходят кодами агента (`blocks.Reason`); порядок слов — порядок таблицы, а не порядок кодов в ответе: строка
«⛔ Заблокирован …» одна и та же, в каком бы порядке агент ни перечислил причины. Тихая блокировка администратором
пользователю и держателю не называется — её видит только администратор.
"""
from __future__ import annotations

from typing import Final, Iterable

SILENT: Final = "admin_silent"

_PROFILE: Final = {
    "expiry": "подписка истекла",
    "traffic_profile": "исчерпан лимит трафика",
    SILENT: "администратором · без уведомления",
    "admin_notified": "администратором",
    "user": "владельцем",
    "paused": "на паузе",
}
_DEVICE: Final = {
    "expiry": "подписка истекла",
    "traffic_device": "исчерпан лимит устройства",
    "traffic_profile": "исчерпан лимит профиля",
    SILENT: "администратором · без уведомления",
    "admin_notified": "администратором",
    "user": "владельцем",
    "paused": "подписка на паузе",
}

BLOCK: Final = "🔒 Заблокировать"
UNBLOCK: Final = "🔓 Разблокировать"


def _words(table: dict[str, str], reasons: Iterable[str], for_admin: bool) -> list[str]:
    got = set(reasons)
    if not for_admin:
        got.discard(SILENT)
    return [word for code, word in table.items() if code in got]


def profile_reasons(reasons: Iterable[str], *, for_admin: bool) -> list[str]:
    """Причины на профиле словами, по порядку таблицы."""
    return _words(_PROFILE, reasons, for_admin)


def device_reasons(reasons: Iterable[str], *, for_admin: bool) -> list[str]:
    """Причины на устройстве словами, по порядку таблицы."""
    return _words(_DEVICE, reasons, for_admin)


__all__ = ["BLOCK", "SILENT", "UNBLOCK", "device_reasons", "profile_reasons"]
