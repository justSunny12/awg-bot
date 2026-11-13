"""transit.py — экран «🔀 VPN-транзит» прежней сборкой — для реестра экранов вне события.

Обработчики экрана и правки своих списков — gwlan.py (над клиентом агента); в событии реестр
рисует экран там же (bot/screens/gwbot). Здесь — сборка над сервисами для вызова без события
(обработчик общего раздела позван напрямую).
"""
from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.handlers.common import call
from awgbot.bot.handlers import gateway as pkg       # имена пакета — через него: их подменяют тесты
from .gwlan import LAN_DOMAINS_MAX                    # noqa: F401 — прежнее имя пакета


async def _own_info(services) -> dict:
    info, _checks = await call(services.own_status)
    return info


async def _transit_screen(services, chat_id: int):
    """(текст, клавиатура) экрана «🔀 VPN-транзит»: факты, списки, свои
    домены кнопками."""
    from awgbot.bot import paging
    st = await pkg._status(services, fresh=False)
    items = await call(services.lan_own_lists)
    return (texts.gateway_transit_text(st, items, await pkg._own_info(services),
                                       virtual=await call(services.lan_virtual), bot=pkg._bot_username(services)),
            kb.gateway_transit_kb(items, page=paging.page_of(chat_id, "lanlist")))
