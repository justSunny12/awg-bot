"""panel.py — панель бота шлюза без события: после перезапуска бота, первая панель после установки,
главный экран роли для реестра экранов.

Обработчики панели — home.py (над клиентом агента). Здесь — то, что зовут без события чата: старт
процесса (обещание «вернётся через несколько секунд», первая панель) и реестр экранов вне события.
У старта клиента агента в руках нет — это прежняя сборка над сервисами процесса; в событии реестр
рисует панель над агентом (bot/screens/gwbot).
"""
from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import store
from awgbot.bot import texts
from awgbot.bot.handlers.common import call, send_menu_to
from awgbot.runtime import linkclient
from awgbot.bot.handlers import gateway as pkg       # имена пакета — через него: их подменяют тесты
from ._router import log, router                      # noqa: F401 — прежние имена пакета

# Файл первого применения с поставкой внутри — несколько МБ, и под чужим
# именем его узнают только по началу: качаем до предела скачивания Bot API
# (20 МБ), крупнее — заведомо не наш файл (случайно пересланное видео).
_BUNDLE_MAX_BYTES = 20 * 1024 * 1024


def _snapshot_max_age() -> float:
    """Снимок тика годится для панели, пока не старше двух тиков: пропущенный
    тик — уже повод сходить живьём, а не показывать позавчерашнее."""
    from awgbot.common import settings
    return 2 * 60 * settings.get_int("app.gateway.monitor_minutes", 3)


async def _status(services, fresh: bool):
    """fresh — живой снимок (и он же сохраняется для следующих показов);
    иначе снимок последнего тика, если свежий, а нет — живой."""
    if not fresh:
        st = await call(services.cached_status, pkg._snapshot_max_age())
        if st is not None:
            return st
        return await call(services.snapshot)
    await call(services.invalidate_static)               # «Статус»: и статику живьём
    return await call(services.snapshot)


def _has_problems(st) -> bool:
    """Есть ли на панели что чинить: те же 🔴, что в «🩺 Здоровье», и сбой SMART."""
    from awgbot.bot.screens import gwbot
    return gwbot.has_problems(st)


def _bot_username(services) -> str:
    """Имя бота для ссылок «/start …» в тексте панели; до get_me — пусто, текст без ссылки."""
    return getattr(services, "bot_username", "") or ""


async def _upd(services) -> dict:
    """Команда обновления с сервера AWG — строкой панели (идёт; не удалась)."""
    if not hasattr(services, "upd_panel"):
        return {}
    upd = await call(services.upd_panel)
    if upd.get("state") == "failed":
        upd["server_bot"] = await call(services.link_server_bot)
    return upd


async def _panel_parts(services, *, fresh: bool = False):
    """Текст и клавиатура панели — для показа без входящего сообщения. В событии — над клиентом
    агента; вне события (старт процесса) — прежней сборкой."""
    from awgbot.bot.screens import bridge, gwbot
    agent = bridge.get("agent")
    if agent is not None:
        return await gwbot.panel_parts(agent, bridge.get("bot"), fresh=fresh)
    st = await pkg._status(services, fresh=fresh)
    pending = await call(services.cfg_questions)
    return (texts.gateway_panel(st, await _upd(services), linkclient.view(), pending, _bot_username(services)),
            kb.gateway_panel_kb(bool(getattr(st, "lan", None)), pending=len(pending), broken=_has_problems(st)))


async def _panel(target, services, cb=None, fresh: bool = False, keep_id=None) -> None:
    """Панель живым меню — для старой кнопки из меню прежних выпусков (роутер устаревших кнопок
    зовёт её с сервисами): в событии собирается над агентом (`_panel_parts`)."""
    from awgbot.bot.handlers.common import edit_nav, send_menu
    text, markup = await pkg._panel_parts(services, fresh=fresh)
    if cb is not None:
        await edit_nav(cb, services, text, markup)
    else:
        await send_menu(target, services, text, markup, keep_id=keep_id)


async def panel_main_parts(services, chat_id: int):
    """Панель агента — главный экран роли (BotRole.main_screen)."""
    return await pkg._panel_parts(services)


async def restore_panel_after_restart(bot, services) -> None:
    """Исполнить обещание «вернётся через несколько секунд» — как у основного:
    обещание подменяется отчётом и остаётся в чате, панель — следующим
    сообщением. Зовётся новым процессом на старте."""
    # обещание — отметка интерфейса в хранилище бота; прежняя запись у сервисов (её ставил процесс до
    # этой версии) исполняется так же
    waiting = await call(store.of(services).restart_wait_take)
    if waiting is None:
        waiting = await call(services.pop_restart_wait)
    if waiting is None:
        return
    chat_id, mid = waiting
    try:
        await bot.edit_message_text(texts.BOT_RESTARTED, chat_id=chat_id,
                                    message_id=mid, reply_markup=None)
    except Exception:                                  # noqa: BLE001
        pass
    await send_menu_to(bot, services, chat_id, *await pkg._panel_parts(services))


async def send_first_panel(bot, services) -> None:
    """Первый запуск после установки: панель админу сама, если диалог уже
    есть — при опознании кодом админ боту писал, и установщик обещает «бот
    напишет сам». Из файла первого применения диалога нет: Telegram не даёт
    боту начать первым, отправка не проходит — молчим, панель придёт на
    /start, как и сказано в инструкции. Дошла — администратор активирован в
    этом боте; уже активирован — первая панель не нужна."""
    from awgbot.common import config
    attn = services.agent.attn
    if await call(attn.own_channel):
        return
    chat = int(config.ADMIN_ID or 0)
    try:
        await send_menu_to(bot, services, chat, *await pkg._panel_parts(services))
    except Exception:                                  # noqa: BLE001
        return                                         # диалога ещё нет
    await call(attn.mark, chat)
