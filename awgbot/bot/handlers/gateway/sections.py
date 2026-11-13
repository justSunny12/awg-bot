"""sections.py — ролевые разделы бота шлюза для общих разделов настроек и реестра экранов.

Экраны «🛡 SSH-доступ» и «🔀 VPN-транзит» для `sections.screen` (br.role_screens) и реестра экранов:
в событии — над клиентом агента (bot/screens/gwbot), вне события (обработчик позван напрямую) —
прежней сборкой над сервисами. Обработчики разделов — gwssh.py и gwlan.py.
"""
from __future__ import annotations

from aiogram.types import CallbackQuery
from awgbot.common import config
from awgbot.bot.roles import GATEWAY
from awgbot.bot.callbacks import GwCB
from awgbot.bot.handlers.common import call, edit_nav
from awgbot.bot.handlers import gateway as pkg       # имена пакета — через него: их подменяют тесты


# ── ролевые разделы агента: SSH-доступ и VPN-транзит; общие — bot/sections ──

def _ssh_section(services):
    from awgbot.bot.screens import gwbot
    return gwbot.ssh_parts_of(services.ssh_screen(), pkg._bot_username(services))


_SECTIONS = {"ssh": _ssh_section}


async def _section(sec: str, services, key: str = ""):
    """Экран ролевого раздела агента — для sections.screen (br.role_screens)
    и реестра экранов: «ssh» и «lan»; прочее — панель."""
    from awgbot.bot.screens import bridge, gwbot
    agent, chat = bridge.get("agent"), config.ADMIN_ID     # страница списка — по чату администратора, как прежде
    if agent is not None:
        if sec == "lan":
            return await gwbot.transit_parts(agent, bridge.get("bot"), chat)
        if sec == "ssh":
            return await gwbot.ssh_parts(agent, bridge.get("bot"))
        return await pkg._panel_parts(services)
    if sec == "lan":
        return await pkg._transit_screen(services, chat)
    if sec in pkg._SECTIONS:
        return await call(pkg._SECTIONS[sec], services)
    return await pkg._panel_parts(services)


async def _render(cb: CallbackQuery, services, sec: str) -> None:
    await edit_nav(cb, services, *await pkg._section(sec, services))


async def _shared(cb: CallbackQuery, callback_data: GwCB, services, state=None) -> bool:
    """Колбэк общего раздела — диспетчеру sections (из тестов, которые зовут
    прежние обработчики напрямую); True — обработан."""
    from awgbot.bot import sections as secs
    packed = secs.resolve(GATEWAY, callback_data.pack())
    if packed is None:
        return False
    await secs.handle(cb, packed, services, state, GATEWAY)
    return True


def _hooks():
    from awgbot.bot import sections as secs
    return secs.hooks_for(GATEWAY)
