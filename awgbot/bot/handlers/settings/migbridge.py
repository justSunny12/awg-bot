"""migbridge.py — экраны переезда профилей и то, что для них пока строит прежний слой.

Экраны переезда ходят к агенту (handlers/settings/migration.py, migprep.py), но вокруг них есть
части, которых у агента для бота нет:
  • раздел «🔧 Сервис», куда итог переезда возвращает следующим сообщением, — его рисуют общие
    разделы над сервисами;
  • имя бота для ссылок «и ещё N» — у сервисов, его ставит сборка процесса;
  • шлюзы на прежнем аплинке и шлюз без бота — модуль слотов на провод боту не выставлен;
  • ждёт ли ядро нового поколения переезда — файл поколения читается слоем хоста;
  • экран подготовки переезда: интерфейс, порт и подсеть как они развёрнуты сейчас — чтения нет;
  • отложенный перезапуск после финала: отметка ожидания, пауза кворума и сам перезапуск — у
    обновлений и резерва.
Сервисы мост берёт из данных события (bot/screens/bridge), а не из рук обработчика: переведённый
обработчик о прежнем слое не знает. Мост живёт, пока эти части не перейдут к агенту.
"""
from __future__ import annotations

import asyncio
from typing import Any

from awgbot.bot.handlers.common import call
from awgbot.bot.roles import MAIN
from awgbot.bot.screens import bridge


def _legacy() -> Any:
    return bridge.get("services")


async def svc_screen() -> tuple[str, Any]:
    """(текст, клавиатура) раздела «🔧 Сервис»."""
    from awgbot.bot import sections
    parts: tuple[str, Any] = await sections.screen("svc", MAIN, _legacy())
    return parts


def bot_username() -> str:
    return getattr(_legacy(), "bot_username", "") or ""


async def old_uplink() -> tuple[list[tuple[str, dict, int]], frozenset[int]]:
    """Шлюзы, не подтвердившие новый аплинк, — [(имя, бот, слот)], и номера слотов, чей шлюз без бота
    (тем новый аплинк подтверждают командой на шлюзе, а не в его чате; решает номер слота тем же
    правилом, что у прочих экранов слота: имена двух слотов могут совпасть)."""
    from awgbot.bot import gwbot
    legacy = _legacy()
    found = await call(legacy.gwcfg_old_uplink)
    no_bot = frozenset([slot for _name, _bot, slot in found if await gwbot.no_bot(legacy, slot)])
    return found, no_bot


def generation_pending() -> bool:
    """Ядро нового поколения ждёт переезда (actions: файл поколения читает слой хоста)."""
    from . import actions
    return actions.generation_pending()


async def prepare_data(port: int) -> dict:
    """Что показать на экране подготовки переезда со своим портом."""
    found: dict = await call(_legacy().migration_prepare_data, port)
    return found


def restart_later(bot: Any, chat_id: int) -> None:
    """Перезапуск после финала переезда сам через срок, если кнопку не нажали (actions)."""
    from . import actions
    actions._keep(asyncio.create_task(actions._restart_after_promotion(bot, _legacy(), chat_id)))


__all__ = ["bot_username", "generation_pending", "old_uplink", "prepare_data", "restart_later", "svc_screen"]
