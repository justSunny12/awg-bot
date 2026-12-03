"""routers.py — один источник маршрутов роли установки и диспетчера.

Процесс бота и тесты собирают диспетчер отсюда — порядок включения живёт в одном месте:

  paging → lists → hide → cancel → home → [маршруты разделов роли по порядку] → stale

Листание — первым: оно запоминает страницу и отдаёт колбэк экрана диспетчеру заново, а данные его кнопки
(`PageCB`) не берёт никто другой; экран «весь список» (`ListCB`) — следом, его листание приходит тем же
путём. «Скрыть» — за ними: его кнопка у обеих ролей и под любым сообщением. «✖️ Отмена» под приглашением к
вводу (`CancelCB`) — у обеих ролей и до разделов: её нажатие приходит, пока диалог раздела открыт, а возврат на
экран-контекст — по реестру экранов, не по разделу.
`/start`, `/code` и главная (`home`) — до разделов: команда начала разговора у любой роли одна. Разделы
администратора («👥 Профили», затем «📱 Устройства и выдача») — только у роли сервера: у шлюза профилей и устройств нет.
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
from awgbot.bot.handlers import cancel, hide, home, stale
from awgbot.bot.handlers.admin import devices, profiles
from awgbot.bot.lists import router as lists_router
from awgbot.bot.middleware import Gate
from awgbot.bot.store import Db


def _sections(word: str) -> list[Router]:
    """Маршруты разделов роли в порядке включения: вход в меню — первым."""
    out = [home.make_router(word)]
    if roles.of(word) is roles.MAIN:
        out.append(profiles.make_router())
        out.append(devices.make_router())
    return out


def routers_for(word: str, show_main: stale.ShowMain | None = None) -> list[Router]:
    """Маршруты роли установки `word` в порядке включения; незнакомое слово — `ValueError`. `show_main` —
    главная устаревшей кнопки; `None` — главная по слову маршрута (`home.show_main`)."""
    if roles.of(word) is None:
        raise ValueError(f"role {word!r}")
    main = show_main if show_main is not None else home.show_main
    return [paging.make_router(), lists_router.make_router(), hide.make_router(), cancel.make_router(),
            *_sections(word),
            stale.make_router(main)]


def make_dispatcher(word: str, *, link: Link, port: telegram_api.Ui, db: Db, show_main: stale.ShowMain | None = None,
                    gate: Gate | None = None) -> Dispatcher:
    """Диспетчер роли: память диалогов, вход снаружи сообщений и нажатий (до фильтров маршрутов — слово роли
    кладёт он), страховка ошибок и маршруты роли. В данных обновления — `db`, `link`, `br` (словарь роли),
    `port` (порт части канала: имя бота для ссылок главных — `identity()`), `gate` (вход: его кэш `whoami` сбрасывают обработчики, поймавшие `denied` сами, и сигнал перемены прав)."""
    br = roles.of(word)
    if br is None:
        raise ValueError(f"role {word!r}")
    main = show_main if show_main is not None else home.show_main
    entry = gate if gate is not None else Gate(link, port, db, main)
    dp = Dispatcher(storage=MemoryStorage())
    dp["db"], dp["link"], dp["br"], dp["port"], dp["gate"] = db, link, br, port, entry
    dp.message.outer_middleware(entry)
    dp.callback_query.outer_middleware(entry)
    dp.errors.register(errors.on_error)
    for router in routers_for(word, main):
        dp.include_router(router)
    return dp


__all__ = ["make_dispatcher", "routers_for"]
