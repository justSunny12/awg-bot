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
        # доступ (роль человека в чате) пока решает AccessMiddleware по базе прежнего слоя
        raise TypeError("диспетчеру бота пока нужен прежний слой: доступ решается по его базе")
    role = role_of(caps)
    db = services.db
    dp = Dispatcher(storage=MemoryStorage())
    dp["agent"] = agent
    dp["services"] = services
    # область — первой: вызовы агента из фильтров и обработчиков события идут от его отправителя
    dp.message.outer_middleware(Scope())
    dp.callback_query.outer_middleware(Scope())
    access = AccessMiddleware(db, fenced=getattr(services, "reserve_quorum_fenced", None) if role in ("client", "guest") else None,
                              pult=getattr(services, "reserve_pult_on", None) if role == "client" else None,   # пульт — у основы
                              # второй аккаунт администратора — у бота сервера, у гостевого экземпляра (привязки
                              # приезжают в реплике) и у бота шлюза (привязки, принятые шлюзом от сервера); код
                              # администратора принимает только бот сервера
                              admins=getattr(services, "admin_accounts", None),
                              admin_code=getattr(services, "admin_code_shaped", None) if role == "client" else None)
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
