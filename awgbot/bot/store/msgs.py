"""Записи сообщений бота: что в сообщении пора править и чем.

Одна запись на сообщение; причины держать её — ссылки на снимки (`keys`, тогда `html` — текст, по которому
правится ссылка), кнопка «Скрыть» в клавиатуре (`kb`, живёт `HIDE_KEEP_S` — такт после полуночи её снимает),
итог первой строкой живого меню (`note`). Ни одной причины — записи нет. Пишет посредник запросов сессии бота
после удачной отправки или правки; читает он же и такт после полуночи.

Каждая функция — одна транзакция: привязка и отпуск снимков идут той же транзакцией, что и запись, — запись и
снимки не расходятся при сбое между шагами. Привязка — только снимка этого чата, живого и ещё никому не
показанного. Ушедшая из текста ссылка отпускает снимок, не удаляя его. Нажатая «Скрыть» и удаление сообщения
снимают запись и (по выбору вызывающего) его снимки без отметки.

Клавиатура хранится JSON-строкой `InlineKeyboardMarkup`; «Скрыть» узнаётся по данным кнопки `hd` (данные
кнопки «Скрыть» бота), кнопки действия — всё остальное. `cap` — текст записи — подпись к фото или файлу:
править её надо правкой подписи.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

from awgbot.proto.types import Moment

from . import expiry, snaps
from .db import Db

# данные кнопки «Скрыть»: у кнопки нет полей, данные — один префикс; `KEEP_CB` — у сообщения, которое остаётся
# в чате, когда кнопка отжила
HIDE_CB = "hd"
KEEP_CB = "hdk"
HIDES = frozenset({HIDE_CB, KEEP_CB})

_COLS = "chat_id, message_id, sent, kb, keys, html, note, cap, upd"


@dataclass(frozen=True)
class Msg:
    chat: int
    mid: int
    sent: Moment
    kb: str
    keys: tuple[str, ...]
    html: str
    note: str
    cap: bool
    upd: Moment


@dataclass(frozen=True)
class Due(Msg):
    """Запись к правке: `dead` — ключи, чьи ссылки снять; `hide` — снять ряд «Скрыть»."""
    dead: tuple[str, ...]
    hide: bool


def _buttons(kb: str | None) -> list[dict[str, object]]:
    """Кнопки клавиатуры из JSON (пусто или нечитаемо — ни одной)."""
    if not kb:
        return []
    try:
        data = json.loads(kb)
    except ValueError:
        return []
    rows = data.get("inline_keyboard") if isinstance(data, dict) else None
    return [b for row in (rows or []) if isinstance(row, list) for b in row if isinstance(b, dict)]


def kb_has_hide(kb: str | None) -> bool:
    """В клавиатуре есть «Скрыть»."""
    return any(str(b.get("callback_data") or "") in HIDES for b in _buttons(kb))


def kb_keeps(kb: str | None) -> bool:
    """«Скрыть» — у сообщения, которое такт не удаляет."""
    return any(str(b.get("callback_data") or "") == KEEP_CB for b in _buttons(kb))


def kb_has_action(kb: str | None) -> bool:
    """В клавиатуре есть кнопки кроме «Скрыть» (живое меню, «⏱ Продлить» и т. п.)."""
    return any(str(b.get("callback_data") or "") not in HIDES for b in _buttons(kb))


def _row(r: tuple[Any, ...]) -> Msg:
    try:
        keys = json.loads(r[4])
    except ValueError:
        keys = []
    keys = keys if isinstance(keys, list) else []
    return Msg(int(r[0]), int(r[1]), Moment(str(r[2])), str(r[3]), tuple(str(k) for k in keys), str(r[5]),
               str(r[6]), bool(r[7]), Moment(str(r[8])))


def _get(cur: sqlite3.Cursor, chat: int, mid: int) -> Msg | None:
    r = cur.execute(f"SELECT {_COLS} FROM ui_msg WHERE chat_id = ? AND message_id = ?",
                    (int(chat), int(mid))).fetchone()
    return _row(r) if r else None


def get(db: Db, chat: int, mid: int) -> Msg | None:
    with db.read() as cur:
        return _get(cur, chat, mid)


def _all(cur: sqlite3.Cursor, chat: int | None) -> list[Msg]:
    if chat is None:
        rows = cur.execute(f"SELECT {_COLS} FROM ui_msg ORDER BY chat_id, message_id").fetchall()
    else:
        rows = cur.execute(f"SELECT {_COLS} FROM ui_msg WHERE chat_id = ? ORDER BY message_id",
                           (int(chat),)).fetchall()
    return [_row(r) for r in rows]


def all(db: Db, chat: int | None = None) -> list[Msg]:    # noqa: A001 — имя операции хранилища
    """Записи — все (такт) или одного чата (правка в действии)."""
    with db.read() as cur:
        return _all(cur, chat)


def _put(cur: sqlite3.Cursor, chat: int, mid: int, sent: str, html: str, kb: str | None, keys: Iterable[str],
         note: str | None, cap: bool | None, now: datetime) -> bool:
    rec = _get(cur, chat, mid)
    cap_now = (rec.cap if rec else False) if cap is None else bool(cap)
    old = list(rec.keys) if rec else []
    want: list[str] = []
    for k in keys:
        k = str(k)
        if k and k not in want:
            want.append(k)
    bound = [k for k in old if k in want]
    new_bound = False
    for k in want:
        if k not in bound and snaps.bind(cur, k, chat, mid, now):
            bound.append(k)
            new_bound = True
    for k in old:
        if k not in want:
            snaps.release(cur, k, mid)
    kb_now = (rec.kb if rec else "") if kb is None else str(kb or "")
    note_now = (rec.note if rec else "") if note is None else str(note or "")
    if not bound and not kb_has_hide(kb_now) and not note_now:
        cur.execute("DELETE FROM ui_msg WHERE chat_id = ? AND message_id = ?", (chat, mid))
        return new_bound
    cur.execute(f"INSERT OR REPLACE INTO ui_msg ({_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (chat, mid, (rec.sent if rec and rec.sent else str(sent or "")), kb_now,
                 json.dumps(bound, ensure_ascii=False), str(html or "") if bound else "", note_now, int(cap_now),
                 expiry.iso(now)))
    return new_bound


def put(db: Db, chat: int, mid: int, sent: str, html: str, kb: str | None, keys: Iterable[str],
        note: str | None, cap: bool | None = None, *, now: datetime) -> bool:
    """Отправка или правка: поля — по новому виду сообщения; `kb`, `note`, `cap` None — не менялись. Ушедшие
    ключи отпущены, новые ключи снимков этого чата, ещё не показанные, привязаны; причин держать запись нет —
    записи нет. Истина — привязалась новая ссылка (вызывающий правит чат: вытесненные — сейчас). Момент
    отправки — первый записанный: правка его не сдвигает."""
    with db.tx() as cur:
        return _put(cur, int(chat), int(mid), sent, html, kb, keys, note, cap, now)


def same(a: Msg, b: Msg) -> bool:
    """Запись не менялась: сравнивается целиком, а не по моменту изменения — правка обработчика в ту же секунду,
    что и чтение записи, момент не сдвигает."""
    return (a.kb, a.keys, a.html, a.note, a.cap, a.upd) == (b.kb, b.keys, b.html, b.note, b.cap, b.upd)


def settle(db: Db, chat: int, mid: int, expect: Msg, sent: str, html: str, kb: str | None, keys: Iterable[str],
           note: str | None, cap: bool | None = None, *, now: datetime) -> bool:
    """Запись по итогу своей правки — как `put`, но только если запись та же, что `expect` (`same`): сверка и
    запись одной транзакцией, иначе запись обработчика между ними была бы затёрта. Записи нет (сообщение удалено,
    «Скрыть», «not found» у правки обработчика) или она изменилась — не пишется ничего: запись по старому плану
    завела бы запись-призрак и привязала бы отпущенные снимки к удалённому сообщению. Истина — записано."""
    chat, mid = int(chat), int(mid)
    with db.tx() as cur:
        rec = _get(cur, chat, mid)
        if rec is None or not same(rec, expect):
            return False
        _put(cur, chat, mid, sent, html, kb, keys, note, cap, now)
    return True


def set_kb(db: Db, chat: int, mid: int, sent: str, kb: str, *, now: datetime) -> None:
    """Правка одной клавиатуры (кнопки сняты нажатием, итоги обновлений): ключи и текст — прежние; «Скрыть»
    ушла и других причин нет — записи нет."""
    with db.tx() as cur:
        rec = _get(cur, chat, mid)
        _put(cur, int(chat), int(mid), sent, rec.html if rec else "", kb, rec.keys if rec else (), None, None,
             now)


def forget(db: Db, chat: int, mid: int, drop_snaps: bool) -> list[str]:
    """Сообщения нет («Скрыть», удаление, «not found»): запись прочь; `drop_snaps` — и его снимки, без
    отметки, иначе снимки отпущены и живут до срока. Ответ — снятые ключи (для строки журнала)."""
    chat, mid = int(chat), int(mid)
    with db.tx() as cur:
        rec = _get(cur, chat, mid)
        if rec is None:
            return []
        cur.execute("DELETE FROM ui_msg WHERE chat_id = ? AND message_id = ?", (chat, mid))
        if drop_snaps:
            cur.executemany("DELETE FROM ui_snap WHERE key = ? AND chat_id = ?", [(k, chat) for k in rec.keys])
            return list(rec.keys)
        for k in rec.keys:
            snaps.release(cur, k, mid)
    return []


def final(db: Db, chat: int, mid: int) -> None:
    """Править нечего и не будет (403, прочие 400): запись прочь, отметки снимков остаются."""
    with db.tx() as cur:
        cur.execute("DELETE FROM ui_msg WHERE chat_id = ? AND message_id = ?", (int(chat), int(mid)))


def _due(cur: sqlite3.Cursor, rec: Msg, now: datetime, tz: tzinfo) -> Due | None:
    dead = tuple(k for k in rec.keys if snaps.dead(cur, k, now))
    hide = kb_has_hide(rec.kb) and expiry.hide_due(rec.sent, now=now, tz=tz)
    if not dead and not hide:
        return None
    return Due(rec.chat, rec.mid, rec.sent, rec.kb, rec.keys, rec.html, rec.note, rec.cap, rec.upd, dead, hide)


def due(db: Db, *, now: datetime, tz: tzinfo, chat: int | None = None) -> list[Due]:
    """Записи к правке: мёртвые ключи и/или «Скрыть» старше `HIDE_KEEP_S` либо безнадёжная."""
    with db.read() as cur:
        return [d for d in (_due(cur, r, now, tz) for r in _all(cur, chat)) if d is not None]


def due_one(db: Db, chat: int, mid: int, *, now: datetime, tz: tzinfo) -> Due | None:
    """Одна запись к правке (перечитывание под замком чата) или None."""
    with db.read() as cur:
        rec = _get(cur, chat, mid)
        return _due(cur, rec, now, tz) if rec else None


def _drop_note(cur: sqlite3.Cursor, chat: int, mid: int, now: datetime) -> None:
    rec = _get(cur, chat, mid)
    if rec and rec.note:
        _put(cur, chat, mid, rec.sent, rec.html, None, rec.keys, "", None, now)


def drop_note(db: Db, chat: int, mid: int, *, now: datetime) -> None:
    """Указатель меню ушёл с сообщения мимо гашения (`/start`, человек удалил сам, правка до итога не
    удалась): итог записи больше не нужен — снять; без других причин записи нет."""
    with db.tx() as cur:
        _drop_note(cur, int(chat), int(mid), now)


def drop_notes(db: Db, chat: int, mids: Iterable[int], *, now: datetime) -> None:
    with db.tx() as cur:
        for mid in mids:
            _drop_note(cur, int(chat), int(mid), now)


def sweep(db: Db, *, now: datetime) -> int:
    """Записи, не менявшиеся дольше `TOMB_TTL_S` (меню ушло мимо гашения и учёта), — прочь; ответ — число
    снятых."""
    with db.tx() as cur:
        gone = [(c, m) for c, m, upd, sent in cur.execute(
            "SELECT chat_id, message_id, upd, sent FROM ui_msg").fetchall()
            if expiry.older_than(str(upd or sent), expiry.TOMB_TTL_S, now)]
        cur.executemany("DELETE FROM ui_msg WHERE chat_id = ? AND message_id = ?", gone)
    return len(gone)
