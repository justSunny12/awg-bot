"""actions.py — переезд профилей, восстановление, шифрование, почта, общий do."""

from __future__ import annotations

import asyncio
import logging
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from awgbot.bot import store
from awgbot.bot import ui
from awgbot.bot.roles import MAIN
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settingscore as core
from awgbot.bot.handlers.common import call

log = logging.getLogger("awgbot.handlers.settings")
from ._router import router
from .inputs import _firewall_action, _migration_prepare, _routing_provision
from .render import _shared

PROMOTED_RESTART_DELAY_S = 60                 # финал переезда: перезапуск сам, если кнопку не нажали
_BG: set = set()                               # ссылки на фоновые задачи — иначе сборщик снимет их на полпути


def _keep(task) -> None:
    _BG.add(task)
    task.add_done_callback(_BG.discard)


async def _restart_after_promotion(bot, services, chat_id: int) -> None:
    """Отложенный перезапуск после финала переезда — то же, что кнопка
    «🔁 Перезапустить сейчас» (bot!): обещание на месте активного меню,
    отметка для нового процесса, плановая пауза кворума, рестарт вне cgroup.
    Админ успел нажать кнопку — обещание уже стоит, второй раз не дёргаем."""
    from awgbot.bot.sections.svc import BOT_RESTARTING
    await asyncio.sleep(PROMOTED_RESTART_DELAY_S)
    try:
        if not await call(services.migration_restart_pending):
            return                                        # отметку снял старт нового процесса
        if await call(services.peek_restart_wait):
            return                                        # кнопка нажата — перезапуск уже в пути
        nav = await call(store.of(services).get_nav_message_id, chat_id)
        if nav:
            try:
                await bot.edit_message_text(BOT_RESTARTING, chat_id=chat_id, message_id=nav, reply_markup=None)
            except Exception:                             # noqa: BLE001 — сообщение могли удалить
                pass
            await call(services.set_restart_wait, chat_id, nav)
        if hasattr(services, "reserve_quorum_pause_actions"):
            from awgbot.runtime import rsvactions
            await rsvactions.run(await call(services.reserve_quorum_pause_actions))
        await call(services.restart_bot)
    except Exception as e:                                # noqa: BLE001
        log.warning("перезапуск после финала переезда не выполнен: %s", e)


def generation_pending() -> bool:
    """Ядро нового поколения ждёт переезда (файл поколения — у слоя хоста): смену
    поколения установщик не начинал, чтобы не подменить цель идущего переезда."""
    from awgbot.infra import awglock
    return bool(awglock.needs_migration())


# ── действия (бэкап сейчас, рестарты, проверка обновлений) ────────────────────
# ── переезд профилей (docs/ROADMAP.md, п.3) ──────────────────────────────────
# Рычаг и оба выхода — над клиентом агента (migration); импорт здесь задаёт его
# место в порядке регистрации: ВЫШЕ общего do_action.
from .migration import migration_action  # noqa: E402,F401

# Восстановление, шифрование, почта, бэкап сейчас, перезапуски — общие разделы
# (bot/sections); сюда их колбэк не доходит. Имена ниже — для тестов, которые
# зовут обработчики напрямую: они передают нажатие тому же диспетчеру.
async def backup_restore_action(cb: CallbackQuery, callback_data: SetCB, services, state: FSMContext):
    await _shared(cb, callback_data, services, state)


async def backup_passphrase_start(cb: CallbackQuery, state: FSMContext, services):
    await _shared(cb, SetCB(sec="backup", act="do", key="enc_set"), services, state)


async def email_action(cb: CallbackQuery, callback_data: SetCB, services, state: FSMContext):
    await _shared(cb, callback_data, services, state)


from aiogram import Router as _Router                                      # noqa: E402
from awgbot.bot import sections as _secs                                   # noqa: E402

# Обработчики ввода (значение, парольная фраза, мастер почты) регистрирует
# роутер общих разделов; те же функции по именам — для тестов.
_core = core.register(_Router(name="settings.dialogs"), _secs.hooks_for(MAIN), default_sec="root")
receive_value, backup_passphrase_first, backup_passphrase_second = (
    _core["receive_value"], _core["passphrase_first"], _core["passphrase_second"])
email_address, email_imap_host, email_imap_port = _core["address"], _core["imap_host"], _core["imap_port"]
email_smtp_host, email_smtp_port, email_password = _core["smtp_host"], _core["smtp_port"], _core["password"]


# ВЫШЕ do_action НАМЕРЕННО. Фильтры проверяются в порядке регистрации, а у
# do_action он широкий (F.act == "do") и перехватил бы sec="mig" целиком:
# ключ не подошёл бы ни к одной его ветке, функция закончилась бы молча —
# без ответа на колбэк, то есть с вечным спиннером на кнопке. По той же
# причине выше стоит и routing_action.
@router.callback_query(SetCB.filter(F.act == "do"))
async def do_action(cb: CallbackQuery, callback_data: SetCB, services):
    if await _shared(cb, callback_data, services):
        return
    key = callback_data.key
    if callback_data.sec == "fw":
        await _firewall_action(cb, callback_data, services)
        return
    if callback_data.sec == "rt" and key == "provision":
        await _routing_provision(cb, services)
        return
    if callback_data.sec == "mig_prep" and key == "go":
        await _migration_prepare(cb, services, callback_data.val)
        return
    await cb.answer(ui.Toast.stale, show_alert=True)

