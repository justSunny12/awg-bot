"""display.py — показ профиля бота в Telegram: имя, описания и меню команд.

Имя и описания берутся из `bot/display.yaml` каталога настроек бота (раздел `bot_identity`): то, что видно в
профиле бота, в том числе без начала диалога, задаёт этот файл, а не правки в BotFather — те живут до
следующего показа. Файла нет или он не разобран — показывать нечего, кроме меню команд.

Отпечаток показанного (имя, описания, версия поставки) хранится в `ui.db`: совпал — ни одного запроса к Bot API
(иначе каждый старт стоил бы три-четыре запроса, а `setMyName` Telegram ограничивает по частоте). Меню команд
стирается и ставится заново одной «Меню» (`/start`): прежние сборки ставили туда и другие команды, а Bot API
хранит их до явной перезаписи. Всё меняется только при новом отпечатке — новая версия переставляет меню и
после ручной правки в BotFather.

Отказ Telegram или сети — строка журнала и старт дальше: показ профиля не важнее опроса. Отпечаток тогда не
пишется, и следующий старт повторит показ целиком.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml
from aiogram import Bot
from aiogram.types import BotCommand

from awgbot.bot.store import Db, meta
from awgbot.render import chat

log = logging.getLogger("awgbot.bot.display")

# каталог настроек бота (`BOT_CONF` установщика); юнит бота пускает его сюда (`ReadWritePaths=`)
CONF_DIR: Final = Path("/etc/awg-bot/bot")
FILE: Final = "display.yaml"
SECTION: Final = "bot_identity"
MENU: Final = "start"                      # единственная команда меню у обеих ролей


@dataclass(frozen=True)
class Shown:
    """Что показать в профиле бота; пустое поле — не трогать."""
    name: str = ""
    description: str = ""
    short: str = ""


def read(conf_dir: Path = CONF_DIR) -> Shown:
    """Имя и описания из файла показа; файла нет или он не разобран — пусто (второе — строкой журнала)."""
    path = conf_dir / FILE
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Shown()
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        log.warning("файл показа %s не прочитан (%s) — имя и описания бота не меняю", path, type(e).__name__)
        return Shown()
    section = raw.get(SECTION) if isinstance(raw, dict) else None
    if not isinstance(section, dict):
        return Shown()

    def text(key: str) -> str:
        value = section.get(key)
        return value if isinstance(value, str) else ""
    return Shown(name=text("name"), description=text("description"), short=text("short_description"))


def fingerprint(shown: Shown, version: str) -> str:
    """Отпечаток показа: имя, описания и версия поставки."""
    return hashlib.sha256("|".join((shown.name, shown.description, shown.short, version)).encode()).hexdigest()[:16]


async def show(bot: Bot, db: Db, shown: Shown, version: str) -> bool:
    """Привести профиль бота к `shown`; `True` — запросы к Bot API делались и прошли, отпечаток записан."""
    mark = fingerprint(shown, version)
    if await db.run(meta.display_print) == mark:
        return False
    try:
        if shown.name and (await bot.get_my_name()).name != shown.name:
            await bot.set_my_name(name=shown.name)
        if shown.description and (await bot.get_my_description()).description != shown.description:
            await bot.set_my_description(description=shown.description)
        if shown.short and (await bot.get_my_short_description()).short_description != shown.short:
            await bot.set_my_short_description(short_description=shown.short)
        await bot.delete_my_commands()
        await bot.set_my_commands([BotCommand(command=MENU, description=chat.MENU_COMMAND)])
    except Exception as e:                                       # noqa: BLE001 — показ профиля не важнее опроса
        log.warning("профиль бота в Telegram не обновлён (%s) — повторю на следующем старте", type(e).__name__)
        return False
    await db.run(meta.set_display_print, mark)
    return True


__all__ = ["CONF_DIR", "FILE", "MENU", "SECTION", "Shown", "fingerprint", "read", "show"]
