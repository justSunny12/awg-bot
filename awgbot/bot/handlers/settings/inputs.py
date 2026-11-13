"""inputs.py — свой DNS-резолвер, порты, ввод значений."""

from __future__ import annotations

import logging
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from awgbot.bot import texts
from awgbot.bot import ui
from awgbot.bot.roles import MAIN
from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settingscore as core
from awgbot.domain.services import ServiceError
from awgbot.bot.handlers.common import call, edit, send_menu
from awgbot.bot.inputs import PORT_MAX, parse_uint

log = logging.getLogger("awgbot.handlers.settings")
from ._router import router
from .render import _render, _shared

# ── свой DNS-резолвер: три решения ───────────────────────────────────────────
# Выше do_action по той же причине, что и остальные специфичные обработчики:
# его фильтр F.act == "do" перехватил бы sec="dns" и промолчал.
@router.callback_query(SetCB.filter((F.sec == "dns") & (F.act == "do")))
async def private_dns_action(cb: CallbackQuery, callback_data: SetCB, services, state: FSMContext):
    key = callback_data.key
    if key == "now":
        # Решение записано, дальше — обычная подготовка переезда: она читает
        # его и говорит, что DNS пользователей станет своим.
        await call(services.set_private_dns_decision, "pending")
        blocked = await call(services.migration_blocked_reason)
        if blocked:
            await cb.answer(texts.private_dns_blocked_toast(blocked), show_alert=True)
            await _render(cb, "srv", services)
            return
        await state.clear()
        await _render(cb, "mig_prep", services)
        await cb.answer(texts.PRIVATE_DNS_LATER)
        return
    # «📥 При переезде» и «☑️ Не нужно» — не подтверждение: итог всплывашкой,
    # на месте — «🖥 Сервер AWG», где решение видно строкой DNS
    if key == "later":
        await call(services.set_private_dns_decision, "pending")
        await _render(cb, "srv", services)
        await cb.answer(texts.PRIVATE_DNS_LATER)
        return
    if key == "never":
        await call(services.set_private_dns_decision, "dismissed")
        await _render(cb, "srv", services)
        await cb.answer(texts.PRIVATE_DNS_DISMISSED)
        return
    await cb.answer(ui.Toast.stale, show_alert=True)


# ── ввод порта для переезда ──────────────────────────────────────────────────
# Обработчики — над клиентом агента (migprep); импорт здесь задаёт их место в
# порядке регистрации: РАНЬШЕ общего edit_value (тот ловит любой act == "edit").
from .migprep import migration_port_ask, migration_port_received  # noqa: E402,F401


# ── порт SSH ─────────────────────────────────────────────────────────────────
# Тоже раньше общего edit_value: ключ "port" — не настройка из SETTINGS_BOUNDS,
# а действие с проверками (занят ли порт, принял ли sshd). Обработчики — над
# клиентом агента (sshport.py); импорт здесь держит их место в порядке регистрации.
from .sshport import ssh_port_ask, ssh_port_received, ssh_port_finisher_action  # noqa: E402,F401


# ── действия раздела «🛡 SSH-доступ» ────────────────────────────────────────
# Фильтр снаружи, снятие адреса из списка, кнопки проверки входа — над клиентом агента (fwacts.py).
# Импорт здесь — после финишера порта (у него свои ключи того же раздела) и раньше общего
# do_action (тот ловит любой act == "do").
from .fwacts import firewall_action  # noqa: E402,F401


# ── ввод значения (FSM) ──────────────────────────────────────────────────────
@router.callback_query(SetCB.filter(F.act == "edit"))
async def edit_value(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, services):
    """Ввод значения ролевых разделов («Сервер», «Подписки»); общих — в sections."""
    if await _shared(cb, callback_data, services, state):
        return
    from awgbot.bot import sections as secs
    await core.start_edit(cb, services, secs.hooks_for(MAIN), state, callback_data.key, callback_data.sec)


async def _migration_prepare(cb: CallbackQuery, services, want_port: str = "") -> None:
    """Поднять новый интерфейс под переезд и перезапустить бота: имя
    интерфейса читается при старте, без рестарта функция не появится."""
    await cb.answer("Поднимаю интерфейс…")
    await edit(cb, texts.MIGRATION_PREPARING, None)
    try:
        res = await call(services.migration_prepare, parse_uint(want_port, 1, PORT_MAX))
    except Exception as e:                                # noqa: BLE001
        # живое меню уже заменено строкой «поднимаю…» — отказ приходит новым
        # живым меню с выходом в раздел, иначе из чата некуда нажать
        await send_menu(cb.message, services, texts.migration_prepare_failed(str(e)), kb.settings_back("srv"))
        return
    # перезапуск — по кнопке: бот читает интерфейсы при старте, а момент
    # выбирает человек («⬅️ Позже» — раздел напомнит)
    await send_menu(cb.message, services, texts.migration_prepared(res), kb.restart_now_or_later())


async def _routing_provision(cb: CallbackQuery, services) -> None:
    """Развернуть обвязку условной маршрутизации. Долго (до минуты) и меняет
    состояние хоста, поэтому: сразу сказать, что идём, и показать итог.
    Разворачивает операция агента `routing.provision` от нажавшего; отказ скрипта —
    его вывод в итоге «не развёрнут», отказ со словами (гостевой экземпляр) — словами."""
    from awgbot.agent.routing.model import SCRIPT
    from awgbot.bot.errors import error_text, spoken
    from awgbot.proto.errors import ApiError
    from .sections import routing_op
    await cb.answer("Разворачиваю…")
    await edit(cb, "🚀 Разворачиваю РФ-доступ на сервере: dnsmasq, NAT, маршруты, линк. "
                   "Это до минуты — не нажимай ничего", None)
    try:
        tail = await routing_op(services, "provision")
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == SCRIPT:
            reason = str(e.data.get("detail") or "")
        elif spoken(e):
            reason = error_text(e)
        else:
            raise
        await send_menu(cb.message, services, texts.routing_provision_failed(reason), kb.settings_back("rt"))
        return
    # Интерфейс линка читается при старте: без рестарта функция спит, экран
    # «🛰 Шлюзы» так и скажет — перезапуск по кнопке, сейчас или позже.
    await send_menu(cb.message, services, texts.routing_provisioned(tail), kb.restart_now_or_later())

