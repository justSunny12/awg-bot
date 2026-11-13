"""slotbridge.py — то, что для экранов слотов шлюзов пока строит прежний слой.

Экраны слотов ходят к модулю слотов агента (handlers/settings/slotcards.py, linkkeys.py, gwtoken.py);
экран «🛰 Шлюзы» и строка набора обновлений карточки — тоже чтениями агента. Мостом остаётся раздел
«🔧 Сервис», куда смена ключей линка и токен бота шлюза возвращают с итогом, — его рисуют общие
разделы над сервисами. Сервисы мост берёт из данных события (bot/screens/bridge), а не из рук
обработчика.
"""
from __future__ import annotations

from typing import Any

from awgbot.bot.screens import bridge


def _legacy() -> Any:
    return bridge.get("services")


async def svc_screen() -> tuple[str, Any]:
    """(текст, клавиатура) раздела «🔧 Сервис» сервера."""
    from awgbot.bot import sections
    from awgbot.bot.roles import MAIN
    parts: tuple[str, Any] = await sections.screen("svc", MAIN, _legacy())
    return parts


__all__ = ["svc_screen"]
