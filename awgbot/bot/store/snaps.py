"""Снимки событий для экрана «весь список» и отметки «больше не хранится».

Итог действия, отчёт или уведомление, чей список не влез, кладут его сюда целиком готовыми строками HTML,
а в тексте оставляют хвост «и ещё N» ссылкой на снимок. Ключ — 10 знаков `[a-z0-9]` из `secrets`: не
перебирается и не совпадает со старым после восстановления базы. Открыть снимок можно только из чата, где он
создан: чужой чат — как неизвестный ключ.

Запись (`keep`) — одной транзакцией с уборкой своего чата: протухшие — в отметки, живых не больше
`PER_CHAT − 1` (вытесняется самый ранний по `seq`), отметок — не больше `TOMBS_PER_CHAT`, отметки старше
`TOMB_TTL_S` — прочь. Снимки чужих чатов на записи не разбираются: их протухшие сжимает такт после полуночи
(`expire_due`) и чтение по ссылке (`get`). Пределы `MAX_ROWS` и `MAX_BYTES`: сверх — последняя строка хвоста,
отрезанное целиком уходит в журнал порциями по `LOG_TAIL_ROWS` строк (строка — до `LOG_ROW_CHARS` знаков),
каждая строка журнала — с ключом снимка и чатом. Слова хвоста пишет вызывающий (`tail(left, cut_here)`):
хранилище знает только, сколько осталось и обрезало ли оно само. `n` в шапке — настоящее число элементов.
Одна строка больше `MAX_BYTES` — снимок не пишется (хвост у вызывающего остаётся текстом).

Отметка остаётся на месте снимка (`gone` — `expired` или `evicted`, экран называет причину); тело снимка при
этом снимается. `message_id` — сообщение, которое показывает снимок (0 — не показан или отпущен): привязку
ведут записи сообщений (`msgs`) теми же транзакциями, что и свои записи.
"""
from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import string
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Literal

from awgbot.proto.types import Moment

from . import expiry
from .db import Db

PER_CHAT = 50
TOMBS_PER_CHAT = 50
MAX_ROWS = 2000
MAX_BYTES = 256 * 1024
LOG_TAIL_ROWS = 50                 # отрезанных строк на одну строку журнала
LOG_ROW_CHARS = 200
KEY_LEN = 10
_ALPHABET = string.ascii_lowercase + string.digits

Why = Literal["expired", "evicted"]

log = logging.getLogger("awgbot.bot.store")


@dataclass(frozen=True)
class Snap:
    """Живой снимок: строки уже с хвостом, `back` — данные кнопки возврата, `n` — число элементов."""
    key: str
    chat: int
    at: Moment
    exp: Moment
    title: str
    n: int
    rows: tuple[str, ...]
    back: str
    message_id: int


@dataclass(frozen=True)
class Stale:
    """Снимка больше нет: срок вышел (`expired`) или вытеснен новыми снимками чата (`evicted`)."""
    at: Moment
    why: Why


def new_key() -> str:
    """Ключ снимка: 10 знаков `[a-z0-9]` из `secrets` (≈ 52 бита)."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(KEY_LEN))


def _tomb(cur: sqlite3.Cursor, keys: Sequence[str], why: Why) -> None:
    # тело снимка уходит вместе с привязкой: отметке нужны только чат, момент и причина
    cur.executemany("UPDATE ui_snap SET gone = ?, rows = '[]', title = '', back = '', message_id = 0 "
                    "WHERE key = ? AND gone = ''", [(why, k) for k in keys])


def _sweep(cur: sqlite3.Cursor, chat: int, now: datetime) -> None:
    """Уборка чата перед записью: место под новый снимок и под его возможную отметку."""
    drop: list[str] = []
    tombs: list[tuple[int, str]] = []
    live: list[tuple[int, str]] = []
    expired: list[str] = []
    for key, seq, at, exp, gone in cur.execute(
            "SELECT key, seq, at, exp, gone FROM ui_snap WHERE chat_id = ?", (chat,)).fetchall():
        if gone:
            if expiry.older_than(at, expiry.TOMB_TTL_S, now):
                drop.append(key)
            else:
                tombs.append((int(seq), key))
        elif expiry.is_due(exp, now):
            expired.append(key)
        else:
            live.append((int(seq), key))
    live.sort()
    evicted = [k for _s, k in live[:max(0, len(live) - (PER_CHAT - 1))]]
    tombs.sort()
    over = len(tombs) + len(expired) + len(evicted) - TOMBS_PER_CHAT
    drop += [k for _s, k in tombs[:max(0, over)]]
    _tomb(cur, expired, "expired")
    _tomb(cur, evicted, "evicted")
    cur.executemany("DELETE FROM ui_snap WHERE key = ?", [(k,) for k in drop])


def _size(title: str, rows: list[str], back: str) -> int:
    return len(json.dumps(rows, ensure_ascii=False).encode()) + len(title.encode()) + len(back.encode())


def _fit(title: str, rows: list[str], back: str, missing: int,
         tail: Callable[[int, bool], str]) -> tuple[int, list[str]]:
    """Сколько строк войдёт и строки снимка с хвостом. Не влезло по объёму — короче на десятую; одна строка
    больше предела — `ValueError`."""
    total = len(rows) + missing                          # источник мог отдать не все
    keep = min(len(rows), MAX_ROWS)
    if keep < total and keep == MAX_ROWS:
        keep -= 1                                         # место под строку хвоста
    while True:
        out = rows[:keep] + ([tail(total - keep, keep < len(rows))] if keep < total else [])
        if _size(title, out, back) <= MAX_BYTES:
            return keep, out
        if keep <= 1:
            raise ValueError(f"one row over {MAX_BYTES} bytes")
        keep = max(1, keep - max(1, keep // 10))


def keep(db: Db, chat: int, title: str, rows: Sequence[str], back: str, n: int | None, missing: int,
         tail: Callable[[int, bool], str], *, now: datetime, tz: tzinfo) -> str:
    """Положить снимок списка; ответ — ключ, пусто — не записан (строка журнала; хвост у вызывающего остаётся
    текстом). `n` — сколько элементов на деле (None — по строкам); `missing` — сколько их источник не передал
    строками (в журнале их нет); `tail(left, cut_here)` — последняя строка снимка, когда вошли не все."""
    try:
        return _keep(db, int(chat), str(title), [str(r) for r in rows], str(back or ""), n,
                     max(0, int(missing or 0)), tail, now, tz)
    except Exception as e:                                # noqa: BLE001 — снимок не должен ронять итог
        log.error("lists: снимок «%s» не записан: %s", title, e)
        return ""


def _keep(db: Db, chat: int, title: str, rows: list[str], back: str, n: int | None, missing: int,
          tail: Callable[[int, bool], str], now: datetime, tz: tzinfo) -> str:
    kept, body = _fit(title, rows, back, missing, tail)
    at = expiry.iso(now)
    exp = expiry.iso(expiry.expires_at(now, tz))
    with db.tx() as cur:
        _sweep(cur, chat, now)
        row = cur.execute("SELECT max(seq) FROM ui_snap WHERE chat_id = ?", (chat,)).fetchone()
        seq = int(row[0] or 0) + 1                        # порядок вытеснения в чате
        key = new_key()
        while cur.execute("SELECT 1 FROM ui_snap WHERE key = ?", (key,)).fetchone() is not None:
            key = new_key()                               # занят — снимком или отметкой любого чата
        cur.execute("INSERT INTO ui_snap (key, chat_id, at, exp, seq, title, n, rows, back) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (key, chat, at, exp, seq, title, int(n if n is not None else len(rows)),
                     json.dumps(body, ensure_ascii=False), back))
    if kept < len(rows):
        # ключ — в каждой строке журнала: по нему снимок сопоставим со ссылкой, когда заголовки одинаковые
        # (две рассылки, два итога «🗺 Подсети»)
        log.info("lists: «%s» (снимок %s, чат %d) — %d строк, в снимок вошли %d, остальные — ниже",
                 title, key, chat, len(rows), kept)
        for start in range(kept, len(rows), LOG_TAIL_ROWS):
            cut = [r[:LOG_ROW_CHARS] for r in rows[start:start + LOG_TAIL_ROWS]]
            log.info("lists: снимок %s — не вошли (строки %d–%d из %d): %s", key, start + 1,
                     start + len(cut), len(rows), cut)
    return key


def get(db: Db, key: str, chat: int, *, now: datetime) -> Snap | Stale | None:
    """Снимок по ключу из этого чата; отметка или наступивший срок — `Stale` (срок наступил при чтении —
    отметка пишется тут же: экран и такт говорят одно и то же); нет или чужой — None со строкой журнала
    (по экрану «больше нет» причину не разобрать)."""
    with db.tx() as cur:
        row = cur.execute("SELECT chat_id, at, exp, seq, title, n, rows, back, message_id, gone "
                          "FROM ui_snap WHERE key = ?", (key,)).fetchone()
        if row is None:
            log.info("lists: снимок %s не найден (чат %d)", key, chat)
            return None
        owner, at, exp, _seq, title, n, raw, back, mid, gone = row
        if int(owner) != int(chat):
            log.info("lists: снимок %s — из другого чата, открывал %d", key, chat)
            return None
        if gone:
            return Stale(Moment(at), "evicted" if gone == "evicted" else "expired")
        if expiry.is_due(exp, now):
            _tomb(cur, [key], "expired")
            return Stale(Moment(at), "expired")
    try:
        rows = json.loads(raw)
    except ValueError:
        log.info("lists: снимок %s — запись не читается (чат %d)", key, chat)
        return None
    return Snap(key, int(owner), Moment(at), Moment(exp), str(title), int(n), tuple(str(r) for r in rows),
                str(back), int(mid))


def expire_due(db: Db, *, now: datetime) -> list[tuple[str, int]]:
    """Такт после полуночи: снимки с наступившим сроком — в отметки (любой чат), отметки старше `TOMB_TTL_S` —
    прочь. Ответ — (ключ, чат) сжатых снимков: их сообщения теперь к правке."""
    with db.tx() as cur:
        due: list[tuple[str, int]] = []
        drop: list[str] = []
        for key, chat, at, exp, gone in cur.execute(
                "SELECT key, chat_id, at, exp, gone FROM ui_snap").fetchall():
            if gone:
                if expiry.older_than(at, expiry.TOMB_TTL_S, now):
                    drop.append(key)
            elif expiry.is_due(exp, now):
                due.append((str(key), int(chat)))
        _tomb(cur, [k for k, _c in due], "expired")
        cur.executemany("DELETE FROM ui_snap WHERE key = ?", [(k,) for k in drop])
    return due


def bind(cur: sqlite3.Cursor, key: str, chat: int, mid: int, now: datetime) -> bool:
    """Привязать снимок к сообщению в транзакции вызывающего: только свой чат, живой и ещё не показанный
    (администратор, вставивший в объявление чужую ссылку, ничего не привяжет). Истина — привязан."""
    row = cur.execute("SELECT chat_id, exp, message_id, gone FROM ui_snap WHERE key = ?", (key,)).fetchone()
    if row is None:
        return False
    owner, exp, bound, gone = row
    if gone or int(owner) != int(chat) or int(bound) not in (0, int(mid)) or expiry.is_due(exp, now):
        return False
    if int(bound) != int(mid):
        cur.execute("UPDATE ui_snap SET message_id = ? WHERE key = ?", (int(mid), key))
    return True                                           # уже этого сообщения — запись терялась


def release(cur: sqlite3.Cursor, key: str, mid: int) -> None:
    """Отпустить снимок (ссылки в сообщении больше нет): привязка снята, снимок живёт до срока — на нём может
    стоять открытый экран «весь список»."""
    cur.execute("UPDATE ui_snap SET message_id = 0 WHERE key = ? AND message_id = ? AND gone = ''", (key, int(mid)))


def dead(cur: sqlite3.Cursor, key: str, now: datetime) -> bool:
    """Ключ записи мёртв: снимка нет, он отметка или срок наступил."""
    row = cur.execute("SELECT exp, gone FROM ui_snap WHERE key = ?", (key,)).fetchone()
    return row is None or bool(row[1]) or expiry.is_due(row[0], now)
