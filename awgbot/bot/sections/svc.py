"""«🔧 Сервис»: перезапуск AWG и бота с подтверждением и ценой словами роли,
итог первой строкой раздела; переезд профилей — у роли с has.migration,
«🔑 Ключи линка» и «🤖 Токен шлюза» шлюзов — у роли с has.gw_emergency
(кнопки ведут в обработчики основного бота: переезд — sec="mig", ключи —
sec="lk", токен — sec="gtk").

Строку переезда экран читает пачкой модуля переезда агента (bot/screens/service),
перезапуск бота — действия модуля обновлений агента: запомнить сообщение «бот
перезапускается» и перезапустить службу; перезапуск AWG сервера — действие модуля
здоровья (сверку метки старта и блокировок после него делает его тело). Чего у агента
этой сборки нет или нет на проводе, остаётся прежнему слою: у шлюза модулей обновлений и
здоровья нет, «несёт ли роль трафик», плановая пауза лидера кворума. Слоты для смены ключей
линка и токена бота шлюза — чтения модуля слотов одной пачкой. Раздел сервера собирается и
над одним клиентом агента (`screen(br, agent)`: возврат в «🔧 Сервис» с итогом экранов
слотов) — тогда «несёт ли трафик» — ответ сервера AWG, он несёт всегда. Вне события
(обработчик позван напрямую) клиента агента нет — всё прежним слоем."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import texts
from awgbot.bot import ui
from awgbot.bot.handlers.common import call, edit_nav
from awgbot.bot.screens import service

from . import conf
from ._kb import back_button
from .base import Confirm

ID, LABEL, BACK = "svc", "🔧 Сервис", "root"
KEYS: tuple[str, ...] = ()
BOUNDS: dict = {}
CYCLES: dict = {}

BOT_RESTARTING = "🔁 Бот перезапускается — вернётся через несколько секунд"


def keyboard(br, migration: str = "", available: bool = False, orphans: int = 0,
             link_keys: bool = False, bot_token: bool = False) -> InlineKeyboardMarkup:
    """Перезапуски парой; переезд — по состоянию: идёт — кто не переехал,
    завершить и отменить; нет — начать (если настроен) и переехавшие после
    отмены (если есть). Последним рядом — «🔑 Ключи линка» и «🤖 Токен шлюза»,
    каждая — если есть шлюз, который умеет такую смену каналом: кнопки редкие
    и аварийные, на рабочих экранах им не место."""
    mig: list = []
    if br.has.migration and available:
        if migration:
            mig = [("👥 Кто не переехал", br.cb.pack("mig", "do", "pending")),
                   [("✅ Завершить", br.cb.pack("mig", "do", "finish")), ("↩️ Отменить", br.cb.pack("mig", "do", "cancel"))]]
        else:
            mig = [("🚚 Начать переезд", br.cb.pack("mig", "do", "start")),
                   (f"⚠️ Переехали до отмены: {orphans}", br.cb.pack("mig", "do", "orphans")) if orphans else None]
    return ui.rows(
        [("🔁 Перезапуск AWG", br.cb.pack(ID, "do", "awg")), ("🔁 Перезапуск бота", br.cb.pack(ID, "do", "bot"))],
        *mig,
        [("🔑 Ключи линка", br.cb.pack("lk", "do", "pick")) if br.has.gw_emergency and link_keys else None,
         ("🤖 Токен шлюза", br.cb.pack("gtk", "do", "pick")) if br.has.gw_emergency and bot_token else None],
        back_button(br))


def _own_updates(agent) -> bool:
    """У сборки агента есть модуль обновлений своей установки (у шлюза — нет)."""
    return agent is not None and "updates" in agent.modules


async def screen(br, services, key: str = ""):
    agent = conf.client_of(services)
    if br.has.migration and agent is not None and "migration" in agent.modules:
        d = await service.migration(agent)                # одна пачка чтений
    elif br.has.migration:
        d = await call(services.svc_screen_data)          # один хоп вместо четырёх
    else:
        d = {"state": "", "progress": None, "available": False, "orphans": 0}
    if br.has.gw_emergency and agent is not None and "slots" in agent.modules:
        rekeys, tokens = await agent.batch(agent.slots.rekey_slots.call(), agent.slots.token_slots.call())
        link_keys, bot_token = bool(rekeys), bool(tokens)
    else:
        link_keys = bool(await call(services.gateway_rekey_slots)) if br.has.gw_emergency else False
        bot_token = bool(await call(services.gateway_token_slots)) if br.has.gw_emergency else False
    # сервер AWG несёт трафик всегда; у клиента агента вместо прежнего слоя (раздел над агентом) — тоже он
    carries = await call(services.carries_traffic) if hasattr(services, "carries_traffic") else True
    return (texts.settings_svc_text(br, d["state"], d["progress"], d["available"], carries=carries),
            keyboard(br, d["state"], available=d["available"], orphans=d["orphans"], link_keys=link_keys,
                     bot_token=bot_token))


async def _awg_question(ctx) -> str:
    return texts.svc_confirm_awg(ctx.br, await call(ctx.services.carries_traffic))


async def _awg_restart(ctx) -> str:
    """Итог первой строкой раздела у обеих ролей: «✅ AWG перезапущен» /
    «⚠️ AWG не перезапущен: причина»."""
    await ctx.cb.answer("Перезапускаю AWG…")           # ответ сразу: рестарт может идти долго
    agent = conf.client_of(ctx.services)
    if service.restarts_awg(agent):
        ok, detail = await service.restart_awg(agent)      # сервер: действие модуля здоровья от нажавшего
    else:
        ok, detail = await call(ctx.services.restart_awg)
    # хвост роли — следующий шаг при отказе (агент: «причина в «🩺 Здоровье»»)
    hint = ctx.br.awg_restart_fail_hint
    return ui.result(ok, "AWG перезапущен", "AWG не перезапущен", detail) + (f" — {hint}" if hint and not ok else "")


async def _bot_question(ctx) -> str:
    return texts.svc_confirm_bot(ctx.br)


async def _bot_restart(ctx) -> None:
    """Обещание на месте меню; исполняет его новый процесс, подменяя это же
    сообщение панелью (restore_panel_after_restart). Рестарт — вне cgroup."""
    await ctx.cb.answer("Перезапускаю бота…")
    await edit_nav(ctx.cb, ctx.services, BOT_RESTARTING, None)
    agent = conf.client_of(ctx.services)
    msg = ctx.cb.message
    from awgbot.bot import roles, store
    if _own_updates(agent):
        await agent.updates.restart_wait_put(msg.chat.id, msg.message_id)
    elif getattr(ctx, "br", None) is roles.GATEWAY:
        # бот шлюза: обещание — отметка интерфейса в хранилище бота (исполняет handlers/gateway/panel)
        await call(store.of(ctx.services).restart_wait_put, msg.chat.id, msg.message_id)
    else:
        await call(ctx.services.set_restart_wait, msg.chat.id, msg.message_id)
    if hasattr(ctx.services, "reserve_quorum_pause_actions"):
        from awgbot.runtime import rsvactions
        await rsvactions.run(await call(ctx.services.reserve_quorum_pause_actions))   # кворум: плановая пауза лидера
    if _own_updates(agent):
        await agent.updates.restart()
    else:
        await call(ctx.services.restart_bot)
    return None


ACTIONS = {"awg": Confirm(question=_awg_question, label="🔁 Перезапустить", run=_awg_restart),
           "bot": Confirm(question=_bot_question, label="🔁 Перезапустить", run=_bot_restart)}
