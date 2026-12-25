"""invite.py — слова приглашения профиля у администратора: текст для пересылки, экран приглашения, перевыпуск и
его отказ. Подписи «📤 Отправить» и «📋 Скопировать» — общие с приглашением другу, они в `render/chat.py`.

Строки — из простых значений: ссылка с кодом, имя, предел мест (0 — без предела), предел трафика в байтах (0 — без
предела), конец подписки как показан (`None` — бессрочная). Год в дате — только не текущий (часы показа).
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.profiles import terms
from awgbot.render.textfmt.base import _e
from awgbot.render.units import traffic_month

TO_CARD: Final = "👤 В карточку"
REISSUED: Final = "Приглашение перевыпущено"
ACTIVE: Final = "Пользователь уже активирован — инвайт не нужен"

INVITE_FORWARD_TEMPLATE: Final = (
    "Привет! Тебе открыт доступ в свободный интернет 🎉\n"
    "Жми ссылку и «Запустить» — дальше подскажу\n"
    "{link}"
)


def invite_plain(link: str) -> str:
    """Текст для пересылки — его же несут кнопки «📤 Отправить» и «📋 Скопировать»."""
    return INVITE_FORWARD_TEMPLATE.format(link=link)


def invite_screen(clock: Clock, link: str, name: str, *, device_limit: int, traffic_limit: int,
                  end: Moment | None, new: bool) -> str:
    """Приглашение одним сообщением: текст для пересылки, черта, чьё оно — имя без ссылки (в карточку ведёт
    кнопка), пределы и срок. `new` — только что заведённый профиль; иначе — перевыпуск, прежний код погашен."""
    till = f"до {clock.end_bare(end)}" if end is not None else "бессрочно"
    who = _e(name)
    said = (f"☝️ Отправь приглашение владельцу профиля {who} — по нему откроется профиль:" if new
            else f"☝️ Новое приглашение для профиля {who} — отправь его владельцу, прежнее больше не работает:")
    return (f"{invite_plain(link)}\n—\n{said}\n"
            f"{terms.devices(device_limit)} · {traffic_month(traffic_limit)} · {till}")


__all__ = ["ACTIVE", "INVITE_FORWARD_TEMPLATE", "REISSUED", "TO_CARD", "invite_plain", "invite_screen"]
