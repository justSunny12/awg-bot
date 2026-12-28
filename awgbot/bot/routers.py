"""routers.py — один источник маршрутов роли установки и диспетчера.

Процесс бота и тесты собирают диспетчер отсюда — порядок включения живёт в одном месте:

  paging → lists → hide → cancel → door → join_code → home → [маршруты разделов роли по порядку] → stale

Листание — первым: оно запоминает страницу и отдаёт колбэк экрана диспетчеру заново, а данные его кнопки
(`PageCB`) не берёт никто другой; экран «весь список» (`ListCB`) — следом, его листание приходит тем же
путём. «Скрыть» — за ними: его кнопка под любым сообщением. «✖️ Отмена» под приглашением к
вводу (`CancelCB`) — до разделов: её нажатие приходит, пока диалог раздела открыт, а возврат на
экран-контекст — по реестру экранов, не по разделу. Дверь — слово в тексте (`GoCB`) — тоже до них: она ведёт на
экран любого раздела, какой бы диалог ни был открыт. Код с экрана шлюза, присланный администратором (`join_code`), — раньше
разделов: ввод, открытый в меню, забрал бы его себе; текст, который не код, идёт дальше.
`/start`, `/code` и главная (`home`) — до разделов: команда начала разговора одна. Разделы
администратора — «👥 Профили», «📱 Устройства и выдача», обзоры («📶 Онлайн», «📊 Трафик», «🚚 Переезд»),
«Объявление», «⚙️ Настройки», «🛰 Шлюзы»; пользователя — «💳 Подписка»; пользователя и
гостя — «📱 Устройства», «❓ Как подключить»; всех трёх ролей — «РФ-доступ».
Устаревшая кнопка — последней: туда падает
любое нажатие, которое не разобрал никто раньше. Маршруты — фабрики: в одном процессе (тесты) строятся несколько
диспетчеров, а один `Router` в два диспетчера не включить.

Роль установки — слово роли привета агента (`server`); слово роли человека в обновлении кладёт вход.
"""
from __future__ import annotations

from aiogram import Dispatcher, Router
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.bot import errors, paging, roles
from awgbot.bot.agent import Link
from awgbot.bot.handlers import cancel, door, guide, hide, home, lost_input, rfaccess, stale
from awgbot.bot.handlers.admin import broadcast, devices, gateways, overview, profiles, remarks, settings
from awgbot.bot.handlers.admin.gateways import joincode
from awgbot.bot.handlers.client import devices as own_devices
from awgbot.bot.handlers.client import subscriptions
from awgbot.bot.lists import router as lists_router
from awgbot.bot.middleware import Gate
from awgbot.bot.store import Db


def _sections() -> list[Router]:
    """Маршруты разделов роли в порядке включения: вход в меню — первым."""
    return [home.make_router(), profiles.make_router(), devices.make_router(), overview.make_router(),
            broadcast.make_router(), settings.make_router(), gateways.make_router(), remarks.make_router(),
            subscriptions.make_router(), own_devices.make_router(), guide.make_router(), rfaccess.make_router()]


def routers_for(word: str, show_main: stale.ShowMain | None = None) -> list[Router]:
    """Маршруты роли установки `word` в порядке включения; незнакомое слово — `ValueError`. `show_main` —
    главная устаревшей кнопки; `None` — главная по слову маршрута (`home.show_main`)."""
    if roles.of(word) is None:
        raise ValueError(f"role {word!r}")
    main = show_main if show_main is not None else home.show_main
    return [paging.make_router(), lists_router.make_router(), hide.make_router(), cancel.make_router(),
            door.make_router(), joincode.make_router(),
            *_sections(), lost_input.make_router(),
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
