"""heal.py — часть пакета lists/msgs: правка сообщений по записям.

Одна правка на сообщение: мёртвые ключи — ссылки подписью (`scan.strip`), «Скрыть» старше суток — по чату
(`Aged`): у администратора ряд прочь (`scan.without_hide`), сообщение остаётся; у остальных такт удаляет сообщение
целиком, как нажатая «Скрыть» (`hide.on_hidden`), — иначе чат зарастает уведомлениями; кроме того, что человеку
оставлено (`HideKeepCB`, объявление): там уходит только ряд. Удалить нельзя (Telegram
даёт только первые 48 часов) — прочь только ряд. Чей чат, говорит агент; не узнать — «Скрыть» и сообщение остаются
до повтора. В действии «Скрыть» не трогают: её срок — дело такта.

Меняется текст — editMessageText с клавиатурой, какая сейчас (правка без reply_markup сняла бы её), у богатого
сообщения — им же, богатым телом (`bot/tg/rich`), подпись к фото
или файлу (запись с `cap`) — editMessageCaption, только кнопки — editMessageReplyMarkup.
Удачная правка (и «message is not modified») обновляет запись сама: посредник (`watch`) видит свою же правку, но
при «not modified» ответа нет.

Отказы Telegram: «message to edit not found» — человек удалил сообщение: снимки и запись прочь без отметки;
прочие 400 и 403 — править нечего и не будет: запись прочь, отметки остаются; 429 — в действии не ждать: повтор
фоновой задачей через retry_after (не дольше `RETRY_MAX_S`), на такте — подождать (не дольше `WAIT_429_S`) и
продолжить, второй 429 — остаток чата следующему проходу; сеть, 5xx, 401 и незнакомый ответ — запись остаётся,
повторят догон и такт.

Темп — единый темп запросов бота (`bot/tg/pace.py`: чат — раз в секунду, бот — 20 стартов в секунду); здесь —
только замок чата (запись перечитывается под ним) и окно чатов прохода такта.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Final, Literal

from aiogram.exceptions import (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError,
                                TelegramRetryAfter, TelegramServerError, TelegramUnauthorizedError)
from aiogram.types import LinkPreviewOptions

from awgbot.bot.store import Db, msgs, snaps
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import rich

from . import OWN, Spawn, scan
from .hide import on_hidden

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger(__name__)

RETRY_MAX_S: Final = 600       # фоновый повтор после 429 в действии — не дольше
WAIT_429_S: Final = 60         # ожидание после 429 на такте — не дольше
ACTION_MAX: Final = 3          # правок в действии за раз: остальное — такту
WINDOW: Final = 6              # чатов в работе разом на такте
_NO_PREVIEW: Final = LinkPreviewOptions(is_disabled=True)
_SAME: Final = "message is not modified"
_GONE: Final = ("message to edit not found", "message to delete not found")

Outcome = Literal["ok", "deleted", "noop", "gone", "final", "later", "flood"]
Aged = Literal["button", "message", "keep"]     # «Скрыть» старше суток: снять ряд, удалить сообщение, не трогать
Admins = Callable[[], Awaitable[frozenset[int] | None]]    # чаты администратора; None — не узнать

_locks: dict[int, asyncio.Lock] = {}
_retry: dict[tuple[int, int], int] = {}     # (чат, номер) → сколько ждать после 429 (такт читает)


def _lock(chat: int) -> asyncio.Lock:
    lock = _locks.get(chat)
    if lock is None:
        lock = _locks[chat] = asyncio.Lock()
    return lock


def _plan(rec: msgs.Due) -> tuple[str, str, bool]:
    """(новый HTML, новая клавиатура, меняется ли текст) по записи к правке."""
    html2 = scan.strip(rec.html, rec.dead) if rec.dead else rec.html
    kb2 = scan.without_hide(rec.kb) if rec.hide else rec.kb
    return html2, kb2, bool(rec.dead) and html2 != rec.html


async def _edit(bot: Bot, rec: msgs.Due, html2: str, kb2: str, text_changes: bool) -> None:
    markup = scan.markup_from(kb2)
    if text_changes and rec.cap:
        await bot.edit_message_caption(chat_id=rec.chat, message_id=rec.mid, caption=html2, reply_markup=markup)
    elif text_changes and scan.is_rich(rec.html):               # по тексту до правки: снятая ссылка могла быть последней кнопкой
        await rich.edit(bot, rec.chat, rec.mid, html2, markup)
    elif text_changes:
        await bot.edit_message_text(text=html2, chat_id=rec.chat, message_id=rec.mid, reply_markup=markup,
                                    link_preview_options=_NO_PREVIEW)
    else:
        await bot.edit_message_reply_markup(chat_id=rec.chat, message_id=rec.mid, reply_markup=markup)


async def heal_one(bot: Bot, db: Db, chat: int, mid: int, *, now: datetime, tz: tzinfo, in_action: bool,
                   spawn: Spawn | None = None, aged: Aged = "button") -> Outcome:
    """Поправить одно сообщение по записи; `aged` — что делать со «Скрыть» старше суток. Итог: `ok` (поправлено
    или уже было), `deleted` (удалено вместе с записью и снимками), `noop` (править уже нечего —
    поправил параллельный проход), `gone` (сообщения нет), `final` (править нечего и не будет), `later` (сеть —
    повтор позже), `flood` (429 — сколько ждать, в `_retry[(чат, номер)]`; в действии повтор уже поставлен
    фоновой задачей через `spawn`; без него правка в действии не начинается — `ValueError`)."""
    if in_action and spawn is None:
        # повтор после 429 в действии ставится только фоновой задачей: без исполнителя он потерялся бы молча
        raise ValueError("in_action requires spawn")
    pace = tg_pace.of(bot)
    wait = 0
    stuck = False                                                # удалить нельзя — останется снять ряд
    async with _lock(chat):
        # темп — до перечитывания: окно между чтением записи и правкой минимально
        await pace.turn(chat)
        # запись перечитывается под замком чата: две правки разом (вытеснение из двух действий, такт и догон) —
        # вторая увидит уже поправленное и ничего не пошлёт
        rec = await db.run(msgs.due_one, chat, mid, now=now, tz=tz)
        if rec is None:
            return "noop"
        if rec.hide and aged == "keep":
            if not rec.dead:
                return "noop"
            rec = dataclasses.replace(rec, hide=False)
        drop = rec.hide and aged == "message" and not msgs.kb_keeps(rec.kb)
        html2, kb2, text_changes = _plan(rec)
        dead = list(rec.dead)
        if not text_changes and not rec.hide:
            # ссылки мёртвые, а в тексте их нет (запись без html): снять ключи, править нечего
            await db.run(msgs.put, chat, mid, rec.sent, html2, None, [k for k in scan.keys(html2) if k not in dead],
                         None, now=now)
            return "ok"
        token = OWN.set(True)
        try:
            if drop:
                await bot.delete_message(chat_id=chat, message_id=mid)
            else:
                await _edit(bot, rec, html2, kb2, text_changes)
        except TelegramRetryAfter as e:
            wait = min(int(e.retry_after or 0) or WAIT_429_S, RETRY_MAX_S if in_action else WAIT_429_S)
            log.info("lists: сообщение %d чата %d — правка отложена (429, %d с), повтор %s", mid, chat, wait,
                     "фоновой задачей" if in_action else "тактом")
            _retry[(chat, mid)] = wait
        except TelegramBadRequest as e:
            why = (e.message or "").lower()
            if any(m in why for m in _GONE):
                keys = await db.run(msgs.forget, chat, mid, True)
                if keys:
                    log.info("lists: сообщение %d чата %d удалено — снимки %s сняты", mid, chat, keys)
                return "gone"
            stuck = drop
            if not drop and _SAME not in why:
                await db.run(msgs.final, chat, mid)
                # только класс: описание отказа может нести текст сообщения
                log.info("lists: сообщение %d чата %d не поправить (%s) — запись снята, снимки %s отвечают "
                         "отметкой", mid, chat, type(e).__name__, dead)
                return "final"
        except TelegramForbiddenError as e:
            await db.run(msgs.final, chat, mid)
            log.info("lists: сообщение %d чата %d не поправить (%s) — запись снята, снимки %s отвечают отметкой",
                     mid, chat, type(e).__name__, dead)
            return "final"
        except (TelegramNetworkError, TelegramServerError, TelegramUnauthorizedError) as e:
            log.info("lists: сообщение %d чата %d — правка отложена (%s), повтор тактом", mid, chat,
                     type(e).__name__)
            return "later"
        except Exception as e:                                   # noqa: BLE001 — ответ не JSON, незнакомый код
            log.warning("lists: сообщение %d чата %d — правка отложена (%s), повтор тактом", mid, chat,
                        type(e).__name__)
            return "later"
        finally:
            OWN.reset(token)
        if drop and not wait and not stuck:
            await on_hidden(db, chat, mid)
            return "deleted"
        if not wait and not stuck:
            await _settle(db, rec, html2, kb2, now)
            return "ok"
    if stuck:
        return await heal_one(bot, db, chat, mid, now=now, tz=tz, in_action=in_action, spawn=spawn, aged="button")
    # повтор ставится вне замка и после снятия признака своей правки: задача не держит чат и не наследует его
    if in_action and spawn is not None:
        spawn(_retry_later(bot, db, chat, mid, wait, now=now + timedelta(seconds=wait), tz=tz, aged=aged))
    return "flood"


async def _settle(db: Db, rec: msgs.Due, html2: str, kb2: str, now: datetime) -> None:
    """Запись — по новому виду сообщения (посредник при «not modified» ответа не видел)."""
    chat, mid, dead = rec.chat, rec.mid, list(rec.dead)
    # итог живого меню тоже без мёртвых ссылок — иначе след вернул бы их в чат
    note = scan.strip(rec.note, dead) if dead and rec.note else None
    # сверка с прочитанным и запись — одной транзакцией: обработчик поправил то же сообщение, пока шла правка
    # (его запись новее), или запись снята (удаление, «Скрыть», «not found» у его правки) — не писать
    if not await db.run(msgs.settle, chat, mid, rec, rec.sent, html2, kb2,
                        [k for k in scan.keys(html2) if k not in dead], note, now=now):
        log.info("lists: сообщение %d чата %d — запись изменилась во время правки, оставлена", mid, chat)
        return
    if dead:
        log.info("lists: сообщение %d чата %d — ссылки на снимки %s сняты правкой", mid, chat, dead)


async def _retry_later(bot: Bot, db: Db, chat: int, mid: int, wait: int, *, now: datetime, tz: tzinfo,
                       aged: Aged) -> None:
    await tg_pace.of(bot).sleep(wait)
    _retry.pop((chat, mid), None)
    try:
        if await heal_one(bot, db, chat, mid, now=now, tz=tz, in_action=False, aged=aged) == "flood":
            _retry.pop((chat, mid), None)                        # второй 429 — остаток такту
    except Exception as e:                                       # noqa: BLE001 — повтор такта остаётся
        log.warning("lists: повтор правки сообщения %d чата %d не удался: %s", mid, chat, type(e).__name__)


async def heal_chat(bot: Bot, db: Db, chat: int, *, now: datetime, tz: tzinfo, spawn: Spawn) -> int:
    """Правка чата в действии (привязалась новая ссылка): сообщения с мёртвыми ключами — сейчас, до ответа
    обработчику. Ответ — число поправленных."""
    recs = await db.run(msgs.due, now=now, tz=tz, chat=chat)
    done = 0
    for rec in [r for r in recs if r.dead][:ACTION_MAX]:         # остальное — такту: обработчик не ждёт
        if (rec.chat, rec.mid) in _retry:
            continue                                             # уже ждёт повтора после 429
        out = await heal_one(bot, db, rec.chat, rec.mid, now=now, tz=tz, in_action=True, spawn=spawn,
                             aged="keep")
        if out == "ok":
            done += 1
        elif out in ("flood", "later"):
            # под тем же запретом или без связи остальные получили бы тот же отказ, а обработчик ждал бы каждую
            # до срока запроса; их подберут фоновый повтор, догон и такт
            break
    return done


async def nightly(bot: Bot, db: Db, *, now: datetime, tz: tzinfo, admins: Admins) -> dict[str, int]:
    """Проход такта после полуночи и догона на старте: снимки с истёкшим сроком — в отметки, записи к правке — по
    одной правке на сообщение; `admins` зовётся, только когда есть «Скрыть» старше суток, — раз на проход; чаты —
    окном по `WINDOW`, темп чата и бота — единый темп запросов. Нечего делать — ни одного запроса в Telegram."""
    expired = await db.run(snaps.expire_due, now=now)
    swept = await db.run(msgs.sweep, now=now)                    # записи, которым некого править: старше 90 дней
    if swept:
        log.info("lists: такт — снято записей сообщений без дела: %d", swept)
    by_chat: dict[int, list[msgs.Due]] = {}
    recs = await db.run(msgs.due, now=now, tz=tz)
    for rec in recs:
        by_chat.setdefault(rec.chat, []).append(rec)
    known = await admins() if any(rec.hide for rec in recs) else None
    stats = {"expired": len(expired), "links": 0, "hide": 0, "deleted": 0, "later": 0}
    pace = tg_pace.of(bot)

    async def one_chat(items: list[msgs.Due]) -> None:
        waited = False
        aged: Aged = "keep" if known is None else "button" if items[0].chat in known else "message"
        for i, rec in enumerate(items):
            left = rec.hide and aged == "keep"                   # чей чат, не узнать — «Скрыть» ждёт повтора
            if left and not rec.dead:
                stats["later"] += 1
                continue
            out = await heal_one(bot, db, rec.chat, rec.mid, now=now, tz=tz, in_action=False, aged=aged)
            if out == "flood":
                key = (rec.chat, rec.mid)
                if not waited:
                    # первый 429 в чате — подождать, сколько просят (не дольше WAIT_429_S), и повторить
                    waited = True
                    await pace.sleep(min(_retry.pop(key, WAIT_429_S), WAIT_429_S))
                    out = await heal_one(bot, db, rec.chat, rec.mid, now=now, tz=tz, in_action=False, aged=aged)
                if out == "flood":
                    _retry.pop(key, None)
                    stats["later"] += len(items) - i             # остаток чата — догону или следующему такту
                    return
            if out == "ok":
                stats["links"] += 1 if rec.dead else 0
                stats["hide"] += 1 if rec.hide and not left else 0
            elif out == "deleted":
                stats["deleted"] += 1
            if out == "later" or left and out == "ok":
                stats["later"] += 1

    for r in await pace.window(list(by_chat.values()), one_chat, n=WINDOW):
        if isinstance(r, BaseException):
            log.warning("lists: такт — чат не поправлен: %s", type(r).__name__)
    # строка — всегда, и когда делать было нечего: по журналу видно, что такт прошёл
    log.info("lists: такт — истекло снимков %d, поправлено ссылок %d, снято «Скрыть» %d, удалено сообщений %d, "
             "отложено %d", stats["expired"], stats["links"], stats["hide"], stats["deleted"], stats["later"])
    return stats


__all__ = ["ACTION_MAX", "RETRY_MAX_S", "WAIT_429_S", "WINDOW", "Admins", "Aged", "Outcome", "heal_chat", "heal_one",
           "nightly"]
