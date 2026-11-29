"""display.py — показ профиля бота в Telegram: имя, описания и меню команд.

Имя и описания берутся из `bot/display.yaml` каталога настроек бота (раздел `bot_identity`) и только у
сервера: то, что видно в профиле бота, в том числе без начала диалога, задаёт этот файл, а не правки в
BotFather — те живут до следующего показа. Профиль бота шлюза установка не трогает, как и прежде. Файла нет
или он не разобран — показывать нечего, кроме меню команд.

Отпечаток показанного (имя, описания, версия поставки и номер бота) хранится в `ui.db`: совпал — ни одного
запроса к Bot API (иначе каждый старт стоил бы три-четыре запроса, а `setMyName` Telegram ограничивает по
частоте). Номер бота — в отпечатке: новый токен другого бота при том же файле показа — другой профиль, его
надо показать. Меню команд — у обеих ролей, отдельным шагом: стирается и ставится заново одной «Меню»
(`/start`) — прежние сборки ставили туда и другие команды, а Bot API хранит их до явной перезаписи; отказ
правки имени меню не отменяет. Всё меняется только при новом отпечатке — новая версия переставляет меню и
после ручной правки в BotFather.

Отказ Telegram или сети — строка журнала с методом Bot API и старт дальше: показ профиля не важнее опроса.
Отпечаток тогда не пишется, и следующий старт повторит показ целиком.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from aiogram import Bot
from aiogram.types import BotCommand
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from awgbot.bot.store import Db, meta
from awgbot.render import chat

log = logging.getLogger("awgbot.bot.display")

# каталог настроек бота (`BOT_CONF` установщика); юнит бота пускает его сюда (`ReadWritePaths=`)
CONF_DIR: Final = Path("/etc/awg-bot/bot")
FILE: Final = "display.yaml"
SECTION: Final = "bot_identity"
MENU: Final = "start"                      # единственная команда меню у обеих ролей
SHOWN_BY: Final = "server"                 # слово роли, у которой имя и описания — из файла показа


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
        # безопасный разбор без расширений C: файл правят руками, и в нём не должно быть ничего, кроме данных
        raw: Any = YAML(typ="safe", pure=True).load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Shown()
    except (OSError, ValueError, YAMLError) as e:                # ValueError — и неверная кодировка
        log.warning("файл показа %s не прочитан (%s) — имя и описания бота не меняю", path, type(e).__name__)
        return Shown()
    section = raw.get(SECTION) if isinstance(raw, dict) else None
    if not isinstance(section, dict):
        return Shown()

    def text(key: str) -> str:
        value = section.get(key)
        return value if isinstance(value, str) else ""
    return Shown(name=text("name"), description=text("description"), short=text("short_description"))


def wanted(role: str, conf_dir: Path = CONF_DIR) -> Shown:
    """Что показать роли: серверу — файл показа, шлюзу — ничего, кроме меню команд."""
    return read(conf_dir) if role == SHOWN_BY else Shown()


def fingerprint(shown: Shown, version: str, bot_id: int | None) -> str:
    """Отпечаток показа: имя, описания, версия поставки и номер бота."""
    parts = (shown.name, shown.description, shown.short, version, "" if bot_id is None else str(bot_id))
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


async def _profile(bot: Bot, shown: Shown) -> str:
    """Имя и описания; ответ — метод Bot API, на котором остановился отказ (пусто — прошло)."""
    step = ""
    try:
        if shown.name:
            step = "getMyName"
            if (await bot.get_my_name()).name != shown.name:
                step = "setMyName"
                await bot.set_my_name(name=shown.name)
        if shown.description:
            step = "getMyDescription"
            if (await bot.get_my_description()).description != shown.description:
                step = "setMyDescription"
                await bot.set_my_description(description=shown.description)
        if shown.short:
            step = "getMyShortDescription"
            if (await bot.get_my_short_description()).short_description != shown.short:
                step = "setMyShortDescription"
                await bot.set_my_short_description(short_description=shown.short)
    except Exception as e:                                       # noqa: BLE001 — показ профиля не важнее опроса
        log.warning("профиль бота в Telegram не обновлён (%s: %s) — повторю на следующем старте", step,
                    type(e).__name__)
        return step
    return ""


async def _menu(bot: Bot) -> str:
    """Меню команд — одна «Меню»; ответ — метод Bot API, на котором остановился отказ (пусто — прошло)."""
    step = "deleteMyCommands"
    try:
        await bot.delete_my_commands()
        step = "setMyCommands"
        await bot.set_my_commands([BotCommand(command=MENU, description=chat.MENU_COMMAND)])
    except Exception as e:                                       # noqa: BLE001 — меню не важнее опроса
        log.warning("меню команд бота в Telegram не выставлено (%s: %s) — повторю на следующем старте", step,
                    type(e).__name__)
        return step
    return ""


async def show(bot: Bot, db: Db, shown: Shown, version: str, bot_id: int | None) -> bool:
    """Привести профиль бота `bot_id` к `shown` и выставить меню команд; `True` — запросы к Bot API делались и
    прошли, отпечаток записан."""
    mark = fingerprint(shown, version, bot_id)
    if await db.run(meta.display_print) == mark:
        return False
    failed = await _profile(bot, shown)
    failed = await _menu(bot) or failed
    if failed:
        return False
    await db.run(meta.set_display_print, mark)
    return True


__all__ = ["CONF_DIR", "FILE", "MENU", "SECTION", "SHOWN_BY", "Shown", "fingerprint", "read", "show", "wanted"]
