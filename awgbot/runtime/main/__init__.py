"""
main/ — точка входа. Собирает всё вместе и запускает бота.

Порядок старта:
  1. валидация секретов, инициализация БД
  2. бот (HTML parse_mode) + диспетчер роли (bot/routers.py: middleware и
     роутеры в порядке включения — один источник для запуска и тестов)
  3. seed детекта рестарта и статуса сервера
  4. первичная реконсиляция состава пиров и блокировок
  5. вотчдог (inotify) + планировщик (APScheduler)
  6. polling до остановки; на выходе — аккуратное закрытие

Части: common — журнал (под journald без времени в строке, вне — ISO со
смещением в поясе бота; логгер apscheduler — только WARNING, задания резерва
идут раз в несколько секунд), строка пояса на старте и метки в каталоге
данных;
startup — стартовые уведомления и финишеры (меню команд, переезд, свой DNS,
реконсиляция, итог обновления, имя бота, перезагрузка хоста, пояс после
обновления); alive — отметка жизни для сторожа обновления по ответу
Telegram на getUpdates; gateway — сборка и запуск роли
gateway (run_gateway); gwnobot — шлюз без бота: та же роль без Telegram
(run_gateway_nobot); guest — гость в гостевом режиме, без
поллинга, со слушателем вебхука (run_guest); join — агент шлюза в режиме
сопряжения, без Telegram (run_join); client — сборка и запуск основной роли (main).
Запуск модулем — __main__.

Всё, что тянет aiogram и бота (Bot и его настройки, рассылка, диспетчер,
планировщик сервера, финишеры, входы с ботом), пакет отдаёт при первом обращении,
а не при импорте: шлюз без бота собирается этим же пакетом, и aiogram в его
процесс не попадает.
"""

from __future__ import annotations

import logging

from awgbot.common import config  # noqa: F401
from awgbot.common import settings  # noqa: F401
from awgbot.infra import awg  # noqa: F401
from awgbot.infra.db import Database
from awgbot.domain.services import Services
from awgbot.runtime.watcher import AwgWatcher
from awgbot.runtime.conf_watcher import ConfWatcher

from .common import FRESH_INSTALL_MARKER, bot_agent, log, log_formatter, log_zone  # noqa: E402

# Журнал: под journald время ставит journald, вне — ISO со смещением в поясе бота.
_log_handler = logging.StreamHandler()
_log_handler.setFormatter(log_formatter())
logging.basicConfig(level=logging.INFO, handlers=[_log_handler])
# задания планировщика резерва идут раз в 3–5 с: их «Running/executed job» на
# INFO вытесняли бы из журнала всё остальное за минуты — только сбои
logging.getLogger("apscheduler").setLevel(logging.WARNING)

# части зовут через пакет всё, что подменяют тесты (Bot, Database, Services,
# ConfWatcher, bot_agent, make_dispatcher, notify_one, функции старта)
from .join import join_pending, run_join  # noqa: E402
from .gwnobot import run_gateway_nobot  # noqa: E402
from .client import main  # noqa: E402

_STARTUP = ("_menu_command", "_notify_migration_needed", "_notify_private_dns_offer", "do_reconcile",
            "report_update_result", "_sync_bot_identity", "_announce_reboot")

__all__ = ["Bot", "TelegramUnauthorizedError", "DefaultBotProperties", "ParseMode", "config", "settings", "awg",
           "Database", "Services", "notify_one", "send_notifications", "make_dispatcher", "setup_scheduler",
           "AwgWatcher", "ConfWatcher", "FRESH_INSTALL_MARKER", "bot_agent", "log", "log_zone",
           "_menu_command", "_notify_migration_needed", "_notify_private_dns_offer", "do_reconcile",
           "report_update_result", "_sync_bot_identity", "_announce_reboot",
           "run_gateway", "run_gateway_nobot", "run_guest", "join_pending", "run_join", "main"]


def __getattr__(name: str) -> object:
    """Имена с aiogram и ботом — при первом обращении (см. шапку); взятое остаётся
    на пакете, как прежде при импорте: подмены тестов — поверх него."""
    value: object
    if name == "Bot":
        from aiogram import Bot as value
    elif name == "TelegramUnauthorizedError":
        from aiogram.exceptions import TelegramUnauthorizedError as value
    elif name == "DefaultBotProperties":
        from aiogram.client.default import DefaultBotProperties as value
    elif name == "ParseMode":
        from aiogram.enums import ParseMode as value
    elif name == "notify_one":
        from awgbot.bot.notifier import notify_one as value
    elif name == "send_notifications":
        from awgbot.bot.notifier import send_notifications as value
    elif name == "make_dispatcher":
        from awgbot.bot.routers import make_dispatcher as value
    elif name == "setup_scheduler":
        from awgbot.runtime.scheduler import setup_scheduler as value
    elif name in _STARTUP:
        from . import startup
        value = getattr(startup, name)
    elif name == "run_gateway":
        from .gateway import run_gateway as value
    elif name == "run_guest":
        from .guest import run_guest as value
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()[name] = value
    return value
