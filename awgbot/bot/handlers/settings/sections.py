"""sections.py — открытие разделов, тумблеры, действия РФ-доступа.

РФ-доступ у администратора — операциями модуля маршрутизации агента от нажавшего: «👥 Кому
доступен» и выдача разрешения (события адресатам выпускает тело операции), замер шлюза при
включении, обновление списков сейчас; страницу списка помнит чат смотрящего. Тумблеры доступа и
автопереключения пишет модуль настроек агента, наборы после выключателя сводит его реакция на
запись. Вне события (обработчик позван напрямую, не диспетчером) — те же операции модулем агента в
процессе.
"""

from __future__ import annotations

import logging
from typing import Any

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from awgbot.common import config
from awgbot.bot import texts
from awgbot.bot import ui
from awgbot.bot import keyboards as kb
from awgbot.bot import screens
from awgbot.bot import sections as secs
from awgbot.bot.agent.refusal import tag
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settingscore as core
from awgbot.bot.roles import MAIN
from awgbot.bot.handlers import pick
from awgbot.bot.handlers.common import call, edit, show_main_menu, card_from_main, drop_message
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.handlers.settings")
from ._router import router
from .inputs import _routing_provision
from .render import _render, _screen, _shared

ROUTING_ON = "app.routing.enabled"
FAILOVER_ON = "app.routing.failover.enabled"


# ── открытие раздела ─────────────────────────────────────────────────────────
@router.callback_query(SetCB.filter(F.act == "open"))
async def open_section(cb: CallbackQuery, callback_data: SetCB, services, state: FSMContext):
    """Ролевые разделы; общие — в sections (сюда их колбэк не доходит, вызов
    напрямую — из тестов — передаётся туда же)."""
    if await _shared(cb, callback_data, services, state):
        return
    await state.clear()
    if callback_data.sec == "rt":
        card_from_main(cb.message.chat.id, False)
    await _render(cb, callback_data.sec, services, callback_data.key or "")
    await cb.answer()



USERS_SCOPE = "rt_users"          # область отметок «👥 Кому доступен» в FSM (handlers/pick)


def _viewer_chat(chat_id: int = 0) -> int:
    """Чат смотрящего — страницу «Кому доступен» помнит он: второй аккаунт администратора листает
    свою. Не назван — чат текущего события; вне события — основной аккаунт, как прежде."""
    if chat_id:
        return int(chat_id)
    from awgbot.bot.screens import bridge
    chat = bridge.get("event_chat")
    return int(getattr(chat, "id", 0) or 0) or config.ADMIN_ID


async def routing_op(services, op: str, *args: Any) -> Any:
    """Операция модуля маршрутизации: в событии — агентом от нажавшего; вне события — модулем агента
    в процессе (отказ помечается операцией, как у клиента: слова находит реестр отказов)."""
    from awgbot.bot.sections import conf
    agent = conf.client_of(services)
    if agent is not None:
        return await getattr(agent.routing, op)(*args)
    try:
        return await call(getattr(services.agent.routing, op), *args)
    except ApiError as e:
        raise tag(e, f"routing.{op}")


async def _grantable(services) -> list:
    """Кому можно разрешить доступ: в событии — агентом от нажавшего, вне события — прежним слоем."""
    from awgbot.bot.sections import conf
    agent = conf.client_of(services)
    if agent is not None:
        from awgbot.bot.screens import rfaccess as rf
        return await rf.grantable(agent)
    return await call(services.routing_grantable_clients)


async def _users_screen(services, marks: dict | None = None, chat_id: int = 0, clients: list | None = None):
    """(текст, клавиатура) «👥 Кому доступен» с отметками marks (без них —
    сохранённое, ряда «Применить» нет); clients — уже прочитанные профили."""
    from awgbot.bot.screens import rfaccess as rf
    found = clients if clients is not None else await _grantable(services)
    return rf.users_parts(found, marks, _viewer_chat(chat_id))


@router.callback_query(SetCB.filter((F.sec == "rt_users") & (F.act == "page")))
async def routing_users_page(cb: CallbackQuery, services, state: FSMContext):
    """Листание «Кому доступен»: отметки как есть."""
    clients = await _grantable(services)
    marks = await pick.load(state, USERS_SCOPE, {c.id: bool(c.routing_allowed) for c in clients})
    await edit(cb, *await _users_screen(services, marks, cb.message.chat.id, clients))
    await cb.answer()


async def _put(cb: CallbackQuery, services, key: str, value: bool) -> bool:
    """Записать тумблер доступа модулем настроек агента; отказ — всплывашкой, как прежний отказ
    файла настроек (своих слов у него нет). True — записано."""
    from awgbot.bot.sections import conf
    try:
        await conf.write(services, key, value)
    except conf.Refused as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return False
    return True


# ── тумблеры (bool в YAML или mute обновлений в БД) ───────────────────────────
@router.callback_query(SetCB.filter(F.act == "toggle"))
async def toggle(cb: CallbackQuery, callback_data: SetCB, services):
    if await _shared(cb, callback_data, services):
        return
    key = callback_data.key
    if key in (ROUTING_ON, FAILOVER_ON):
        from awgbot.bot.sections import conf
        held = await conf.read(services, [key])
    if key == ROUTING_ON and held.get_bool(key, False):
        # Выключение бьёт по всем, кому фича разрешена, — только через
        # подтверждение; включение — сразу.
        await edit(cb, texts.ROUTING_DISABLE_CONFIRM, kb.routing_disable_confirm())
        await cb.answer()
        return
    if key == ROUTING_ON:
        # включение — сразу, со всплывашкой итога; состояние системы меняется
        # тут же, не дожидаясь тика монитора (наборы сводит реакция модуля
        # настроек на запись выключателя); шлюз лежит — уведомление с именем
        # и кнопкой «🛰 Шлюзы»: пока фича была выключена, о нём молчали
        if not await _put(cb, services, key, True):
            return
        await _render(cb, "rt", services)
        await cb.answer("РФ-доступ включён")
        from awgbot.bot.screens import rfaccess as rf
        warn = rf.probe_warning(await routing_op(services, "probe"), getattr(services, "bot_username", "") or "")
        if warn:
            await cb.message.answer(warn, reply_markup=kb.append_hide_row(ui.rows(("🛰 Шлюзы", SetCB(sec="rt")))))
        return

    if callback_data.sec == "rt_mon" and key == FAILOVER_ON:
        # тумблер из «Мониторинга» 3.1.0: теперь он на экране «Шлюзы»
        new = not held.get_bool(key, True)
        if not await _put(cb, services, key, new):
            return
        await _render(cb, "rt", services)
        await cb.answer("Автопереключение " + ("включено" if new else "выключено"))
        return

    await core.toggle_bool(cb, services, secs.hooks_for(MAIN), key, callback_data.sec)


@router.callback_query(SetCB.filter((F.sec == "rt") & (F.act == "do")))
async def routing_action(cb: CallbackQuery, callback_data: SetCB, services, state: FSMContext | None = None):
    """Разрешение профилю на РФ-доступ — отметками на экране, применяет «✅
    Применить» операцией агента (routing.profiles_put) на выдачу и на отзыв, адресатам
    говорит её тело. Верхний слой флага: снимая его, гасим эффект, но настройки
    самого пользователя не разрушаем."""
    if callback_data.key == "provision":
        await _routing_provision(cb, services)
        return
    if callback_data.key == "lists_refresh":
        # Колбэк отвечается ОДИН раз — второй ответ Telegram молча роняет.
        # Обновление занимает секунды, спиннер на кнопке их покрывает; итог —
        # числом в ответе, а свежесть видна в перерисованном блоке «Списки».
        # ответ — сразу: скачивание идёт секунды, и к концу колбэк протухал
        # (всплывашка терялась); итог — первой строкой перерисованного раздела
        await cb.answer("Обновляю списки…")
        n = await routing_op(services, "lists_refresh", True)
        from awgbot.bot.texts.fmt import plural_ru, num
        note = f"✅ Списки обновлены: {num(n)} " + plural_ru(int(n), 'запись', 'записи', 'записей')
        text, markup = await _screen("rt_params", services)
        await edit(cb, screens.with_note(text, note), markup)
        return
    if callback_data.key == "off!":
        # подтверждённое выключение фичи целиком (см. toggle); наборы гасит реакция модуля настроек
        if not await _put(cb, services, ROUTING_ON, False):
            return
        await _render(cb, "rt", services)
        await cb.answer("РФ-доступ выключен")
        return
    if callback_data.key in ("bundle_menu", "bundle_cancel", "bundle_home"):
        # кнопки под файлом первого применения прежних выпусков (до 3.1.0 —
        # bundle_menu, затем «🛰 Карточка шлюза» / «⬅️ В меню»): внутри файла
        # ключ линка — сообщение уходит из чата, главная — новым
        await drop_message(cb, services)
        await show_main_menu(cb.message, services, "admin")
        await cb.answer()
        return
    if callback_data.key in ("allow", "allow_all", "allow_apply"):
        await _users_action(cb, callback_data, services, state)
        return
    # снятое действие раздела — кнопка старого сообщения: фильтр раздела забрал
    # колбэк у общего stale-роутера, ответ — тот же, что у него
    from awgbot.bot.handlers.stale import answer_stale
    await answer_stale(cb, services, "admin")


async def _users_action(cb: CallbackQuery, callback_data: SetCB, services, state) -> None:
    clients = await _grantable(services)
    saved = {c.id: bool(c.routing_allowed) for c in clients}
    chat = cb.message.chat.id
    if callback_data.key == "allow_apply":
        marks = await pick.pending(state, USERS_SCOPE)
        changes = pick.changed(marks, saved) if marks is not None else {}
        if not changes:
            await pick.drop(state)
            await edit(cb, *await _users_screen(services, None, chat, clients))
            await cb.answer(ui.Toast.stale, show_alert=True)
            return
        # ответ колбэку — сразу (операция долгая: реконсиляция + dnsmasq);
        # реконсиляция одна на всех разрешённых и одна на всех запрещённых;
        # адресатам выдачи и отзыва говорит тело операции событиями (notify)
        names = {c.id: c.name for c in clients}
        await cb.answer(ui.toast(texts.routing_allowed_toast({names[i]: on for i, on in changes.items()})))
        for target in (True, False):
            ids = [i for i, on in changes.items() if on is target]
            if ids:
                await routing_op(services, "profiles_put", ids, target, True)
        await pick.drop(state)
        await edit(cb, *await _users_screen(services, None, chat))
        return
    marks = await pick.load(state, USERS_SCOPE, saved)
    if callback_data.key == "allow_all":
        marks = pick.toggle_all(marks)
    else:
        cid = int(callback_data.val or 0)
        if cid not in marks:
            await cb.answer(ui.Toast.no_profile, show_alert=True)
            return
        marks[cid] = not marks[cid]
    await pick.store(state, USERS_SCOPE, marks)
    await edit(cb, *await _users_screen(services, marks, chat, clients))
    await cb.answer()
