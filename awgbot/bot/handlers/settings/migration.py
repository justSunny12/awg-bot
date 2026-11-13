"""migration.py — рычаг переезда профилей и оба выхода — над клиентом агента.

Чтения — пачкой экрана (bot/screens/migration): состояние рычага и то, что экран показывает.
Включение, отмена и завершение — операциями агента под ключом нажатия; отказ со словами —
словами реестра отказов (bot/texts/refusals) в записи итога, без слов — наверх, как прежде. То,
чего у агента для этих экранов пока нет (раздел «🔧 Сервис», имя бота для ссылок, шлюзы на
прежнем аплинке, поколение ядра, отложенный перезапуск), — мостом (migbridge).
"""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery
from awgbot.bot import keyboards as kb
from awgbot.bot import links, texts, ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.errors import error_text, spoken
from awgbot.bot.handlers.common import call, edit, send_menu
from awgbot.bot.screens import migration as mg
from awgbot.bot.sections.svc import ID as SERVICE
from awgbot.proto.errors import ApiError

from . import migbridge
from ._router import router

# ключи, которым нужен идущий переезд, и ключи, которым он мешает
_WHILE_RUNNING = frozenset({"pending", "finish", "cancel", "finish!", "cancel!"})
_WHILE_IDLE = frozenset({"start", "start!"})


async def _record(cb: CallbackQuery, store, text: str) -> None:
    """Оставить в чате СЛЕД события и вернуть раздел следующим сообщением.

    Начало, отмена и завершение переезда — из тех событий, о которых потом
    спрашивают «когда это было и чем кончилось». Ветка настроек живёт до
    следующей навигации и унесла бы ответ с собой: экран переписывается, и от
    итога не остаётся ничего.

    На записи одна «Скрыть» (на сутки): это не навигация и второго живого
    меню не создаёт — указатель меню уже у нового (send_menu с keep_id его не
    гасит). Раздел приходит следом новым сообщением, как отчёт о рассылке.
    """
    await edit(cb, text, kb.hide_only())
    await send_menu(cb.message, store, *await migbridge.svc_screen(), keep_id=cb.message.message_id)


async def _snap_more(cb: CallbackQuery, store, title: str, names: list[str], cap: int) -> str:
    """Итог переезда — след: имён больше cap — снимок всех («профиль — устройство»),
    в тексте хвост «и ещё N» ссылкой на него (метку «-n» следу ставит links.mark_new)."""
    from awgbot.bot.lists.snapshot import snap_param_sync
    from awgbot.render.esc import esc
    from awgbot.render.textfmt.tail import more_link
    names = list(names or [])
    if len(names) <= cap:
        return ""
    bot = migbridge.bot_username()
    param = await call(snap_param_sync, store, bot, cb.message.chat.id, "admin", title, [esc(n) for n in names], "", True)
    return more_link(len(names) - cap, bot, param) if param else ""


def _reads(agent, key: str) -> list:
    """Чтения экрана к состоянию рычага — по нажатой кнопке."""
    op = {"start": "start_preview", "pending": "pending", "orphans": "orphan_names", "finish": "finish_preview",
          "cancel": "moved_devices"}.get(key)
    return [] if op is None else [getattr(agent.migration, op).call()]


# ── переезд профилей (docs/ROADMAP.md, п.3) ──────────────────────────────────
@router.callback_query(SetCB.filter((F.sec == "mig") & (F.act == "do")))
async def migration_action(cb: CallbackQuery, callback_data: SetCB, agent, store):
    """Рычаг переезда и оба выхода.

    Ключ с восклицательным знаком — подтверждённое действие. Через
    подтверждение проходят все три: завершение и отмена необратимы по-разному,
    а старт меняет то, что получит КАЖДЫЙ следующий попросивший конфиг. Все
    трое обязаны показать последствия до нажатия, а не после.

    Итог каждого из трёх остаётся в чате отдельным сообщением (_record): экран
    настроек переписывается следующей навигацией, а «когда начали» и «чем
    кончилось» спрашивают потом.
    """
    key = callback_data.key
    state, got = await mg.with_state(agent, *_reads(agent, key))
    if not mg.available(state):
        await cb.answer("Переезд не настроен: пустые ключи в app.yaml", show_alert=True)
        return
    # Сторож состояния. Колбэк приходит и из СТАРОГО сообщения в истории чата
    # (тот же класс, что у раздела маршрутизации): «finish!» с прошлогоднего
    # подтверждения, нажатый после отмены, снёс бы старые пиры орфанов и
    # заархивировал ровно то, что отмена сохранила.
    running = mg.running(state)
    if key in _WHILE_RUNNING and not running:
        await cb.answer("Переезд сейчас не идёт — экран устарел", show_alert=True)
        return
    if key in _WHILE_IDLE and running:
        # зеркальная половина сторожа: «start!» со старого подтверждения,
        # нажатый уже во время переезда, пересобрал бы выдачу вслепую
        await cb.answer("Переезд уже идёт — экран устарел", show_alert=True)
        return

    if key == "start":
        (preview,) = got
        await edit(cb, texts.migration_start_confirm(preview.profiles, preview.devices, preview.create),
                   kb.migration_confirm("start"))
        await cb.answer()
        return

    if key == "start!":
        await _start(cb, agent, store)
        return

    if key in ("pending", "orphans"):
        from awgbot.bot import paging
        from awgbot.bot.keyboards.common import page_row
        rows = mg.pairs(list(got[0]))                    # имена одним проходом
        page = paging.page_of(cb.message.chat.id, f"mig_{key}")
        pg = (texts.migration_pending_page if key == "pending" else texts.migration_orphans_page)(rows, page)
        nav = page_row(f"mig_{key}", 0, pg, SetCB(sec="mig", act="do", key=key))
        await edit(cb, pg.text, ui.rows(nav or None, ui.back(SetCB(sec=SERVICE))))
        await cb.answer()
        return

    if key == "finish":
        (preview,) = got
        dropped, twinless = mg.joined(list(preview.dropped)), mg.joined(list(preview.twinless))
        old_uplink, no_bot = await migbridge.old_uplink()
        more_t = await _snap_more(cb, store, texts.migration.TWINLESS_TITLE, twinless, texts.migration.LIST_CAP)
        await edit(cb, texts.migration_finish_confirm(dropped, old_uplink, migbridge.bot_username(),
                                                     twinless=twinless, more_twinless=more_t, no_bot=no_bot),
                   kb.migration_confirm("finish"))
        await cb.answer()
        return

    if key == "cancel":
        moved = len(got[0])
        await edit(cb, texts.migration_cancel_confirm(moved),
                   kb.migration_confirm("cancel"))
        await cb.answer()
        return

    if key == "finish!":
        await _finish(cb, agent, store)
        return

    if key == "cancel!":
        await cb.answer("Отменяю…")
        try:
            moved = await agent.migration.cancel()
        except ApiError as e:
            if not spoken(e):
                raise
            await _record(cb, store, texts.migration.migration_cancel_refused(error_text(e)))
            return
        await _record(cb, store, texts.migration_cancelled(moved))
        return

    await cb.answer(ui.Toast.stale, show_alert=True)


async def _start(cb: CallbackQuery, agent, store) -> None:
    await cb.answer("Создаю новые конфигурации…")
    try:
        res = mg.start_view(await agent.migration.start())
    except ApiError as e:
        if not spoken(e):
            raise
        # отказ механики (и отказ при пользователях на резерве) — не «не
        # начали молча»: колбэк уже отвечен, итог — следом в чате
        await _record(cb, store, texts.migration.migration_start_refused(error_text(e)))
        return
    cap = texts.migration.STARTED_FAILED_SHOWN if not res.started else texts.migration.LIST_CAP
    more = await _snap_more(cb, store, texts.migration.FAILED_TITLE, res.failed, cap)
    await _record(cb, store, links.mark_new(texts.migration_started(res, more)))


async def _finish(cb: CallbackQuery, agent, store) -> None:
    await cb.answer("Завершаю…")
    try:
        res = await agent.migration.finish()
    except ApiError as e:
        if not spoken(e):
            raise
        # второе нажатие поверх идущего завершения, пользователи на резерве:
        # колбэк уже отвечен — отказ словами в чат, рычаг как был
        await _record(cb, store, texts.migration.migration_finish_refused(error_text(e)))
        return
    dropped, failed = mg.joined(list(res.dropped)), mg.joined(list(res.failed))
    cap = texts.migration.LIST_CAP
    more_f = await _snap_more(cb, store, texts.migration.NOT_REMOVED_TITLE, failed, cap)
    more_d = await _snap_more(cb, store, texts.migration.DROPPED_TITLE, dropped, cap) if not failed else ""
    # итог — до любого перезапуска: перезапуск назначается ниже и идёт не раньше срока или кнопки
    await _record(cb, store, links.mark_new(texts.migration_finished(int(res.pairs), dropped, failed, more_f, more_d)))
    # Смена поколения могла ждать финала этого переезда (установщик её не
    # начинал, чтобы не подменить цель). Теперь очередь дошла.
    if not failed:
        if migbridge.generation_pending() and not mg.available(await mg.lever(agent)):
            await cb.message.answer(texts.migration_generation_pending(),
                                    reply_markup=kb.migration_generation_pending())
    promoted = await agent.migration.promoted_pop()
    if promoted:
        # Новый интерфейс стал основным. Деплой-значения читаются при старте,
        # поэтому рестарт здесь не косметика: без него бот продолжит считать
        # основным погашенный интерфейс и родит следующее устройство на нём.
        # Кнопка ускоряет, но не решает: не нажал — перезапуск сам через
        # минуту; «Позже» здесь открывало бы это окно на неопределённый срок.
        dns = await agent.resolver.info()
        await send_menu(cb.message, store, texts.migration_promoted(promoted, dns.dns1 if dns.mode == "private" else ""),
                        kb.restart_now())
        migbridge.restart_later(cb.message.bot, cb.message.chat.id)


__all__ = ["migration_action"]
