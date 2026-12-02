"""blocks.py — причины закрытия профиля и устройства словами, подписи кнопок блокировки, экраны ручной блокировки
профиля и её снятия, всплывашки исхода.

Причины приходят кодами агента (`blocks.Reason`); порядок слов — порядок таблицы, а не порядок кодов в ответе: строка
«⛔ Заблокирован …» одна и та же, в каком бы порядке агент ни перечислил причины. Тихая блокировка администратором
пользователю и держателю не называется — её видит только администратор.
"""
from __future__ import annotations

from typing import Final, Iterable

from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e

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
UNBLOCK_ALL: Final = "🔓 Снять все"
# ручные причины на кнопках выбора, что снять; блокировка владельцем бывает только у устройства
MANUAL_LABELS: Final = {
    SILENT: "🔕 Блокировка без уведомления",
    "admin_notified": "🔔 Блокировка с уведомлением",
    "user": "👤 Блокировка владельцем",
}
PAUSE_ON_BLOCK_LINE: Final = "Подписка на время блокировки встанет на паузу — дни паузы профиля не расходуются"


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


def pause_toggle(on: bool) -> str:
    """Тумблер приостановки на экране блокировки профиля."""
    return f"⏸️ Пауза: {'вкл' if on else 'выкл'}"


def block_profile_ask(name: str, *, pause: bool) -> str:
    """Экран блокировки профиля: заголовок и строка о приостановке, пока её тумблер включён."""
    return head(f"🔒 Блокировка профиля {_e(name)}") + (f"\n{PAUSE_ON_BLOCK_LINE}" if pause else "")


def unblock_profile_ask(name: str) -> str:
    """Выбор, какую из нескольких ручных блокировок профиля снять."""
    return head(f"🔓 Разблокировка профиля {_e(name)}") + "\nКакую блокировку снять?"


def profile_blocked(name: str, *, silent: bool) -> str:
    """Всплывашка — простой текст, имя как есть: «🔒 Профиль Ксюша заблокирован без уведомления»."""
    return f"🔒 Профиль {name} заблокирован" + (" без уведомления" if silent else "")


def profile_unblocked(name: str) -> str:
    """Пара к `profile_blocked`."""
    return f"🔓 Профиль {name} разблокирован"


__all__ = ["BLOCK", "MANUAL_LABELS", "PAUSE_ON_BLOCK_LINE", "SILENT", "UNBLOCK", "UNBLOCK_ALL", "block_profile_ask",
           "device_reasons", "pause_toggle", "profile_blocked", "profile_reasons", "profile_unblocked",
           "unblock_profile_ask"]
