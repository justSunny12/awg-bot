"""blocks.py — причины закрытия профиля и устройства словами, подписи кнопок блокировки, экраны ручной блокировки
профиля и её снятия, всплывашки исхода.

Причины приходят кодами агента (`blocks.Reason`); порядок слов — порядок таблицы, а не порядок кодов в ответе: строка
«⛔ Заблокирован …» одна и та же, в каком бы порядке агент ни перечислил причины. Тихая блокировка администратором
пользователю и держателю не называется — её видит только администратор.
"""
from __future__ import annotations

from typing import Final, Iterable

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

SILENT: Final = "admin_silent"
NOTIFIED: Final = "admin_notified"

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
# те же на кнопках слоя: вопрос уже назвал, что это блокировка
MANUAL_SHORT: Final = {SILENT: "🔕 Без уведомления", "admin_notified": "🔔 С уведомлением", "user": "👤 Владельцем"}
PAUSE_ON_BLOCK_LINE: Final = "Подписка встанет на паузу — дни паузы профиля не расходуются"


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


def block_profile_ask(name: str, *, pause: bool | None) -> str:
    """Вопрос слоем; `pause` — тумблер приостановки (`None` — подписка без срока: останавливать нечего)."""
    lines = [f"🔒 <b>Заблокировать профиль {_e(name)}?</b>",
             "VPN на всех его устройствах перестанет работать, пока не разблокируешь"]
    if pause is not None:
        lines.append(PAUSE_ON_BLOCK_LINE if pause else "Срок подписки продолжит идти")
    return rich.para(*lines)


UNBLOCK_PROFILE_ASK: Final = rich.para("🔓 <b>Разблокировка профиля</b> — какую блокировку снять?")


def profile_blocked(name: str, *, silent: bool) -> str:
    """Всплывашка — простой текст, имя как есть: «🔒 Профиль Ксюша заблокирован без уведомления»."""
    return f"🔒 Профиль {name} заблокирован" + (" без уведомления" if silent else "")


def profile_unblocked(name: str) -> str:
    """Пара к `profile_blocked`."""
    return f"🔓 Профиль {name} разблокирован"


def one_lifted(reason: str) -> str:
    """Снята одна ручная причина из двух: профиль остаётся закрытым."""
    return f"Снята блокировка {'без уведомления' if reason == SILENT else 'с уведомлением'} — другая осталась"


__all__ = ["BLOCK", "MANUAL_LABELS", "MANUAL_SHORT", "NOTIFIED", "PAUSE_ON_BLOCK_LINE", "SILENT", "UNBLOCK", "UNBLOCK_ALL", "UNBLOCK_PROFILE_ASK",
           "block_profile_ask", "device_reasons", "one_lifted", "pause_toggle", "profile_blocked", "profile_reasons", "profile_unblocked"]
