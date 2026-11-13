"""send.py — часть пакета broadcast (см. __init__): отмена на любом шаге и отправка с отчётом.

Адресаты и отмеченные — чтениями агента (bot/screens/broadcast); снимки отчёта — в хранилище бота
из данных диспетчера (`store`). Само объявление уходит рассылкой бота (notifier.broadcast), как
прежде. Продление с отметкой «дни начислены» и уведомления держателям пишет прежний слой (once),
главную администратора строит он же (bot/screens/bridge)."""
from __future__ import annotations

import time
from awgbot.common import config
from awgbot.bot import texts
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.handlers.common import edit, edit_nav, cleanup_content, send_menu
from awgbot.bot.notifier import send_notifications
from awgbot.bot.screens import bridge
from awgbot.bot.screens import broadcast as bcv
from .targets import router, _last_broadcast_at, _on_cooldown
from .draft import _bc_cancel_render
from . import once
from awgbot.bot.handlers.admin import broadcast as pkg       # имена пакета — через него: их подменяют тесты

ROLE = "admin"


async def _panel(message: Message):
    """Главная администратора (её строит прежний слой — мостом реестра экранов)."""
    parts = await bridge.main_parts(message, ROLE)
    if parts is None:
        raise RuntimeError("главная администратора не собралась")
    return parts


@router.callback_query(BroadcastCB.filter(F.action == "cancel"))
async def broadcast_cancel_h(cb: CallbackQuery, state: FSMContext, store):
    """Отмена на любом шаге: сбросить состояние и вернуться в главное меню.

    Альбом-превью удаляем явно, а не через уборку контента: он не «служебное
    сообщение», а точная копия объявления, и оставить его после отмены значит
    оставить в чате запись, неотличимую от разосланной.

    Сброс здесь и есть смысл этого хендлера. Раньше отмена вела прямо в меню,
    чей хендлер чистит FSM попутно, — работало, но держалось на побочном эффекте
    соседа. Без сброса передумавший на шаге ввода админ остался бы в состоянии
    Broadcast.text, и следующее его сообщение стало бы черновиком объявления.
    """
    _bc_cancel_render(cb.message.chat.id)
    for mid in (await state.get_data()).get("preview_ids") or ():
        if mid == cb.message.message_id:
            continue          # его редактируем в панель, удалять нельзя
        try:
            await cb.bot.delete_message(cb.message.chat.id, mid)
        except Exception:                              # noqa: BLE001
            pass                                       # уже удалено/устарело
    await state.clear()
    await cleanup_content(cb.bot, store, cb.message.chat.id, keep=cb.message.message_id)
    await edit_nav(cb, store, *await _panel(cb.message))
    await cb.answer()


@router.callback_query(BroadcastCB.filter(F.action == "send"))
async def broadcast_send(cb: CallbackQuery, state: FSMContext, agent, store):
    _bc_cancel_render(cb.message.chat.id)
    data = await state.get_data()
    text = data.get("text") or ""
    photos = tuple(data.get("photos") or ())
    sel = tuple(sorted(data.get("targets") or ()))
    # Проверки — ДО сброса черновика: отказ по длине или пустоте оставляет
    # черновик живым, и «сократи и пришли заново» действительно возможно; иначе
    # следующий текст админа уходил бы в никуда, а превью с кнопками — висело.
    # Текст опционален, когда есть картинки: объявление из одних снимков
    # легально, превью прямо спрашивало про пустую подпись.
    if not sel or (not text and not photos):
        await state.clear()
        await cb.answer("Нечего отправлять.", show_alert=True)
        return
    # Страховка от устаревшей кнопки: превью пересобирается при каждом изменении
    # черновика, но кнопка «Отправить» могла пережить его в истории чата, а
    # картинка, добавленная после текста, меняет лимит задним числом. Уйди это
    # в Telegram — каждый получатель вернул бы Bad Request, и отчёт записал бы
    # их в «заблокировали бота».
    extend = bool(data.get("extend"))
    limit = ((config.TG_CAPTION_MAX if photos else config.TG_TEXT_MAX)
             - (texts.extension_reserve() if extend else 0))
    length = int(data.get("text_len") or len(text)) if text else 0
    if length > limit:
        await cb.answer(f"Не отправлено: {length} символов при лимите {limit} "
                        "(с картинками текст едет подписью). Сократи и пришли "
                        "заново.", show_alert=True)
        return
    now = time.monotonic()
    if _on_cooldown(sel, now):
        await cb.answer("Только что уже отправляли — подожди немного.", show_alert=True)
        return
    _last_broadcast_at[sel] = now                # метку ставим ДО await'ов —
    await state.clear()                          # второе нажатие уже отсечётся
    await cb.answer("Рассылаю…")
    # Переписку с набором черновика убираем и здесь, а не только при отмене:
    # после отправки она тем более не нужна, а превью само станет отчётом.
    await cleanup_content(cb.bot, store, cb.message.chat.id, keep=cb.message.message_id)
    await edit(cb, "📢 Рассылаю объявление…", None)   # и кнопки сняты (markup=None)
    tg_ids = (await bcv.look(agent, sel, owners_only=extend)).tg_ids()
    if not tg_ids:
        # ничего не ушло — и паузы повтора нет: она против второго нажатия той же
        # рассылки, а рассылки не было
        _last_broadcast_at.pop(sel, None)
        # итог — правкой текущего сообщения, панель — следующим как единственное
        # живое меню (send_menu её регистрирует; меню на правке регистрировать некому)
        await edit(cb, "Некому отправлять — нет активных получателей.", None)
        await send_menu(cb.message, store, *await _panel(cb.message), keep_id=cb.message.message_id)
        return
    extension = by_tg = None
    shown = text
    if extend:
        # Сначала продлить, потом отправить: человек читает «увеличена» — к
        # этому моменту это уже правда; а недоставка (заблокировал бота)
        # подарка не отменяет — решение принял админ. Шапка у каждого своя.
        # Рассылка, оборванная перезапуском и собранная заново, дней второй раз
        # не даёт (once).
        days = int(data.get("days") or 0)
        plan, notes = await once.extended(sel, days)
        await send_notifications(cb.bot, notes)      # держателям — «доступ вернулся»
        extension = (days, plan)
        by_tg = {e.client.tg_id: texts.announcement_text(texts.extension_header(days, e), text)
                 for e in plan if e.client.tg_id}
        # копия в чате админа — с масками вместо чисел первого адресата
        shown = texts.announcement_text(texts.EXTENSION_HEADER_MASK, text)
    ok, failed = await pkg.broadcast(cb.message.bot, tg_ids, text, photos, by_tg)
    if extend:
        await once.finished()
    after = await bcv.look(agent, sel, owners_only=extend)
    clients = after.selected(sel)
    friends = False if extend else after.friends()
    # Отчёт — ТОЛЬКО факт доставки; само объявление остаётся в чате строкой
    # выше как след разосланного (копии у отправителя нет — Telegram показывает
    # ему лишь собственные реплики боту, а не то, что бот разослал другим).
    # С картинками след — альбом-превью, а cb.message — блок подтверждения под
    # ним: он и редактируется в отчёт. Без картинок cb.message — само превью с
    # текстом и хвостом «Отправляем?»: хвост срезаем (остаётся чистый текст
    # объявления), отчёт приходит следом.
    from awgbot.bot import links
    bot_u = await bcv.bot_name(cb.message.bot)
    # отчёт — след события: ссылки на профили открывают карточку новым сообщением («-n»)
    aud_more, und_more = await _report_snaps(store, cb.message.chat.id, clients, failed, bot_u)
    report = links.mark_new(texts.broadcast_report(clients, friends, ok, failed, extension, bot_username=bot_u,
                                                   audience_more=aud_more, undelivered_more=und_more))
    from awgbot.bot import keyboards as _kb
    if photos:
        await edit(cb, report, _kb.hide_only())                   # отчёт — след со «Скрыть» на сутки
    else:
        await edit(cb, shown, None)
        await cb.message.answer(report, reply_markup=_kb.hide_only())
    # Панель — СЛЕДУЮЩИМ сообщением, со своим обычным текстом и статусами.
    # Прежде отчёт нёс на себе клавиатуру главного меню: тогда он либо
    # переписывался при следующей навигации, либо оставлял в чате второе живое
    # меню — инвариант «одно активное» держать было нечем.
    await send_menu(cb.message, store, *await _panel(cb.message), keep_id=cb.message.message_id)


async def _report_snaps(store, chat_id: int, clients: list, failed, bot_u: str) -> tuple[str, str]:
    """Отчёт рассылки — след события: адресаты сверх NAMES_SHOWN и недоставленные сверх
    названных поимённо — снимками (экран «весь список»), в отчёте хвост — ссылкой
    на снимок; где кончается поимённо, знает текст отчёта (undelivered_tail)."""
    from awgbot.bot.lists.snapshot import snap_param_sync
    from awgbot.bot.texts import broadcast as tb
    from awgbot.bot.texts.fmt import profile_link
    from awgbot.render.textfmt.tail import more_link
    aud = und = ""
    if len(clients) > tb.NAMES_SHOWN:
        rows = [f"профиль {profile_link(c, bot_u)}" for c in clients]
        param = await pkg.call(snap_param_sync, store, bot_u, chat_id, "admin", tb.AUDIENCE_TITLE, rows, "", True)
        aud = more_link(len(clients) - tb.NAMES_SHOWN, bot_u, param) if param else ""
    failed = list(failed) if not isinstance(failed, int) else []
    rest = tb.undelivered_tail(failed, clients)
    if rest > 0:
        rows = tb.undelivered_rows(failed, clients, bot_u)
        param = await pkg.call(snap_param_sync, store, bot_u, chat_id, "admin", tb.UNDELIVERED_TITLE, rows, "", True,
                               len(failed))
        und = more_link(rest, bot_u, param) if param else ""
    return aud, und
