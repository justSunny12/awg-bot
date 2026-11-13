"""routers.py — один источник роутеров роли установки.

Запуск (runtime/main/) и тесты (эталоны экранов гонят события через
настоящий диспетчер роли) собирают диспетчер отсюда — списков роутеров в
двух местах больше нет, и порядок включения живёт здесь один раз:

  paging → lists → hide → cancel → [основной бот: fenced → reply_commands] → sections(br) →
  [роутеры роли по порядку] → stale

Роутеры только одной роли (admin, settings, client, gateway…) — модульные,
в процессе их включает один диспетчер; общие для обеих ролей (листание,
«Скрыть», «✖️ Отмена», общие разделы настроек, устаревшая кнопка) — фабрики:
в одном процессе тестов строятся оба диспетчера, а один Router в два не включить.
"""
from __future__ import annotations

from aiogram import Dispatcher, Router
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.bot.middleware import AccessMiddleware


def routers_for(role: str) -> list[Router]:
    """Роутеры роли установки («client» — основной бот, «gateway» — агент)
    в порядке включения. Импорты ленивые: модуль не тянет хендлеры при загрузке."""
    from awgbot.bot import lists, paging, sections
    from awgbot.bot.handlers import hide, reply_commands, stale
    from awgbot.bot.roles import GATEWAY, GUEST, MAIN
    br = GATEWAY if role == "gateway" else (GUEST if role == "guest" else MAIN)
    # общие разделы — раньше роутеров роли: у тех широкие фильтры (act == "do")
    # экраны «весь список» — сразу за листанием: роль сверяют сами (их фильтры ролей не касаются)
    head = [paging.make_router(), lists.make_router(), hide.make_router(), reply_commands.make_cancel_router()]
    shared = sections.make_router(br)
    if role == "gateway":
        from awgbot.bot.handlers import gateway as gateway_handlers

        async def _gw_main(message, services, role="", client=None):
            await gateway_handlers._panel(message, services)
        # ПОСЛЕДНИМ: кнопка старого меню
        return head + [shared, gateway_handlers.router, stale.make_router(_gw_main)]
    from awgbot.bot.handlers import admin, client, friend, guide, peeradmin, peercode, reply_commands, routing, settings
    from awgbot.bot.handlers.common import show_main_menu
    # reply_commands — до общих разделов (из роутеров роли первым только fenced, сообщений
    # он не берёт): reply-«✖️ Отмена» бьёт раньше
    # FSM ввода (иначе записалась бы как значение); routing ДО client — у обоих
    # роль client, и FSM ввода адресов должен ловиться в routing, а не общим
    # message-хендлером пользователя; stale ПОСЛЕДНИМ
    # peeradmin — до admin и пользователей: роль «админ второго сервера» ничего, кроме
    # своего экрана, не видит
    if role == "guest":
        # гость: роутеры пользователя целиком; админские — за
        # загородкой guest, которая отвечает Т-РГ2 на всё, что действует на хост
        # основы (шлюзы, обновления, бэкапы, сервис, восстановление, переезд)
        from awgbot.bot.handlers import fenced, guest
        return head + [fenced.router, reply_commands.router, shared, guest.router, admin.router, settings.router, guide.router,
                       friend.router, routing.router, client.router, stale.make_router(show_main_menu)]
    # fenced — загородка лишённого кворума лидера (кворум резерва): до кнопок уведомлений
    # (reply_commands), общих разделов и админских — все колбэки админа, кроме раздела
    # «🛟 Резерв», за ней (её обработчики — только роли admin, админ второго сервера
    # проходит); сообщений она не берёт, кроме файла вне ввода, — reply-«✖️ Отмена» по-прежнему
    # раньше FSM; действует только пока сервисы говорят «лишён кворума»
    from awgbot.bot.handlers import admincode, fenced
    # admincode — код администратора сообщением: вне ввода, раньше роутеров ролей (у них широкие фильтры текста)
    return head + [fenced.router, reply_commands.router, admincode.router, shared, peercode.router, peeradmin.router, admin.router,
                   settings.router, guide.router, friend.router, routing.router, client.router, stale.make_router(show_main_menu)]


def role_of(caps) -> str:
    """Роль диспетчера («client», «guest», «gateway» — как у `routers_for`) по возможностям
    сборки агента."""
    from awgbot.bot import roles
    br = roles.of_caps(caps)
    return "gateway" if br is roles.GATEWAY else ("guest" if br is roles.GUEST else "client")


def access_for(role: str, agent, services) -> AccessMiddleware:
    """Охрана входа диспетчера роли `role`: роль человека — у агента («кто я», ограждение, пульт);
    то, чего у агента пока нет, — от прежнего слоя: профиль прежнего вида для хендлеров, аккаунт
    администратора по окружению установки и аккаунты администратора второго сервера (по строке пары).
    Ограждение кворумом — у бота сервера и гостевого экземпляра, пульт и код администратора — только у
    бота сервера."""
    from awgbot.agent.access import api as access_api
    from awgbot.bot import store
    from awgbot.bot.agent import who
    from awgbot.common import config
    db = services.db
    # память «кто это» сбрасывает агент: пока он в одном процессе с ботом — обратным вызовом его точки
    who.follow(access_api.changes())
    # срок «👤 Меню пользователя» — отметка хранилища бота при базе (базы с файлом нет — нет и сессий)
    peer_menu = store.of(services).peer_menu_active if getattr(db, "path", None) else None
    return AccessMiddleware(agent, client_of=db.get_client, install_admin=lambda: config.ADMIN_ID,
                            peer_admin_id=getattr(db, "reserve_peer_admin_id", None),
                            peer_admin_ids=getattr(db, "reserve_peer_admin_ids", None), peer_menu=peer_menu,
                            fence=role in ("client", "guest"), pult=role == "client", admin_code=role == "client")


def make_dispatcher(caps, agent, services=None, *, reattach: bool = False) -> Dispatcher:
    """Диспетчер роли сборки агента (`caps` — его возможности из привета): память FSM,
    клиент агента и сервисы в data, область актора и ключа события и AccessMiddleware
    снаружи (outer — до фильтров роутеров: RoleFilter читает data['role'], который
    кладёт именно он) и роутеры роли по порядку. Обработчик берёт `agent` (клиент
    агента: актор и ключ действия — из события) или, пока не переведён, прежние
    `services`. reattach — для тестов: модульный роутер, уже включённый в другой
    диспетчер, отцепляется и включается сюда."""
    from awgbot.bot.agent import Scope
    from awgbot.bot.errors import on_error
    if services is None:
        # хендлерам, ещё не переведённым на агента, нужен прежний слой — и охране входа профиль прежнего вида
        raise TypeError("диспетчеру бота пока нужен прежний слой: доступ решается по его базе")
    role = role_of(caps)
    dp = Dispatcher(storage=MemoryStorage())
    from awgbot.bot import store
    from awgbot.bot.screens.bridge import Bridge
    dp["agent"] = agent
    dp["services"] = services
    if getattr(getattr(services, "db", None), "path", None):
        dp["store"] = store.of(services)     # хранилище бота — обработчикам, переведённым на агента
    # область — первой: вызовы агента из фильтров и обработчиков события идут от его отправителя
    dp.message.outer_middleware(Scope())
    dp.callback_query.outer_middleware(Scope())
    # данные события — реестру экранов: переход переведённого обработчика на прежний экран (bot/screens/bridge);
    # роль, профиль и «кто я» охрана входа дописывает в тот же словарь данных следом
    dp.message.outer_middleware(Bridge())
    dp.callback_query.outer_middleware(Bridge())
    # второй аккаунт администратора — у бота сервера, у гостевого экземпляра (привязки приезжают в
    # реплике) и у бота шлюза (привязки, принятые шлюзом от сервера): роль по любой привязке называет агент
    access = access_for(role, agent, services)
    dp.message.outer_middleware(access)
    dp.callback_query.outer_middleware(access)
    # агент не ответил обработчику — заглушка по роли из данных и «🔄 Повторить» (bot/screens/retry.py)
    from awgbot.bot.screens import retry
    retry.attach(dp)
    # упавший обработчик — всплывашка или строка «⚠️ …» человеку и трасса в журнал,
    # а не тишина (bot/errors.py); точечные except по-прежнему возвращают живое меню
    dp.errors.register(on_error)
    for r in routers_for(role):
        if reattach:
            r._parent_router = None
        dp.include_router(r)
    return dp
