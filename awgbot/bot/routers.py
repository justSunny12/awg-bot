"""routers.py — один источник маршрутов роли установки и диспетчера.

Процесс бота и тесты собирают диспетчер отсюда — порядок включения живёт в одном месте:

  paging → hide → [маршруты разделов роли по порядку] → stale

Листание — первым: оно запоминает страницу и отдаёт колбэк экрана диспетчеру заново, а данные его кнопки
(`PageCB`) не берёт никто другой. «Скрыть» — следом: его кнопка у обеих ролей и под любым сообщением.
Устаревшая кнопка — последней: туда падает
любое нажатие, которое не разобрал никто раньше. Маршруты — фабрики: в одном процессе (тесты) строятся оба
диспетчера, а один `Router` в два диспетчера не включить.

Роль установки — слово роли привета агента (`server`, `gateway`); слово роли человека в обновлении кладёт вход.
"""
from __future__ import annotations

from aiogram import Dispatcher, Router
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.bot import errors, paging, roles
from awgbot.bot.agent import Link
from awgbot.bot.handlers import hide, stale
from awgbot.bot.middleware import Gate
from awgbot.bot.store import Db


def _sections(word: str) -> list[Router]:
    """Маршруты разделов роли в порядке включения: у каркаса их нет."""
    return []


def routers_for(word: str, show_main: stale.ShowMain) -> list[Router]:
    """Маршруты роли установки `word` в порядке включения; незнакомое слово — `ValueError`."""
    if roles.of(word) is None:
        raise ValueError(f"role {word!r}")
    return [paging.make_router(), hide.make_router(), *_sections(word), stale.make_router(show_main)]


def make_dispatcher(word: str, *, link: Link, port: telegram_api.Ui, db: Db, show_main: stale.ShowMain,
                    gate: Gate | None = None) -> Dispatcher:
    """Диспетчер роли: память диалогов, вход снаружи сообщений и нажатий (до фильтров маршрутов — слово роли
    кладёт он), страховка ошибок и маршруты роли. В данных обновления — `db`, `link`, `br` (словарь роли),
    `gate` (вход: его кэш `whoami` сбрасывают обработчики, поймавшие `denied` сами, и сигнал перемены прав)."""
    br = roles.of(word)
    if br is None:
        raise ValueError(f"role {word!r}")
    entry = gate if gate is not None else Gate(link, port, db, show_main)
    dp = Dispatcher(storage=MemoryStorage())
    dp["db"], dp["link"], dp["br"], dp["gate"] = db, link, br, entry
    dp.message.outer_middleware(entry)
    dp.callback_query.outer_middleware(entry)
    dp.errors.register(errors.on_error)
    for router in routers_for(word, show_main):
        dp.include_router(router)
    return dp


__all__ = ["make_dispatcher", "routers_for"]
