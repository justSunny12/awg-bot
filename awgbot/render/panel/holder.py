"""holder.py — слова главной держателя переданных устройств: приветствие после принятого кода, шапка с именем,
почему доступа нет (по владельцу), подписка владельца одним статусом, расход по устройствам; пустая главная.

Что показать, решает обработчик по ответам агента; здесь — только слова тем же текстом, что видел человек.
Срок подписки владельца держателю не показывается: это дело владельца, держателю важно, работает ли VPN.
"""
from __future__ import annotations

from typing import Final, Literal

from awgbot.render import links
from awgbot.render.panel.client import Owner
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e, deep_link, tg_link, used_of_limit
from awgbot.render.units import volume

NO_DEVICES_HINT: Final = "Попроси у друга новое приглашение и открой ссылку из него"

# статус паузы владельца, которую поставил администратор
ADMIN_PAUSE_STATUS: Final = "⏸️ на паузе (поставил администратор)"

# почему на переданных устройствах нет доступа — по профилю владельца, от самой сильной причины
Closed = Literal["", "traffic", "paused", "expired", "blocked"]
_CLOSED: Final[dict[str, str]] = {
    "traffic": "⛔ У профиля {who} исчерпан лимит трафика — доступ приостановлен",
    "paused": "⏸️ Подписка профиля {who} на паузе — доступ приостановлен",
    "expired": "🔴 У профиля {who} истекла подписка — доступ приостановлен",
    "blocked": "⛔ Профиль {who} заблокирован — доступ приостановлен",
}


def greeting(device_name: str) -> str:
    """Первый экран после принятого кода передачи — сразу выбор платформы, как у пользователя."""
    return f"🎉 Тебе передали устройство «{_e(device_name)}». Где будешь его настраивать?"


def owner_link(owner: Owner) -> str:
    return tg_link(owner.name, owner.tg_id, owner.handle)


def empty_main(name: str) -> str:
    """Главная без переданных устройств: держать нечего — подсказка, где взять новое."""
    return head(f"👋 {_e(name)}", meta=["устройств нет"]) + "\n" + NO_DEVICES_HINT


def status_only(pause: str | None, expired: bool) -> str:
    """Подписка владельца одним статусом; `pause` — вид видимой паузы (`user` — его своя), `None` — её нет."""
    if pause is not None:
        return "⏸️ на паузе" if pause == "user" else ADMIN_PAUSE_STATUS
    if expired:
        return "🔴 истекла"
    return "🟢 активна"


def usage_line(bot_username: str, device: int, name: str, used: int, limit: int) -> str:
    """«📊 Планшет: 0,8 из 100 ГБ» — против предела устройства, иначе профиля владельца; без предела —
    «📊 Планшет: 4 ГБ (безлимит)». Имя — ссылкой на карточку устройства."""
    value = used_of_limit(used, limit) if limit else f"{volume(used)} (безлимит)"
    return f"📊 {deep_link(bot_username, f'{links.DEV}-{device}', name)}: {value}"


def main_text(name: str, server: str, closed: Closed, owner: Owner, status: str, usage: list[str]) -> str:
    """Главная: имя, пустая строка, сервер; почему доступа нет; подписка владельца; расход по устройствам."""
    who = owner_link(owner)
    lines = [head(f"👋 {_e(name)}"), "", server]
    if closed:
        lines.append(_CLOSED[closed].format(who=who))
    lines.append(f"💳 Подписка профиля {who}: {status}")
    lines += usage
    return "\n".join(lines)


__all__ = ["Closed", "NO_DEVICES_HINT", "empty_main", "greeting", "main_text", "owner_link", "status_only",
           "usage_line"]
