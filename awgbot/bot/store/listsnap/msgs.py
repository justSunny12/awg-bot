"""msgs.py — часть пакета listsnap: записи сообщений (таблица `list_msg`).

Одна запись на сообщение; причины держать её — ссылки на снимки (`keys` и
`html`), кнопка «Скрыть» в клавиатуре (`kb`), итог первой строкой живого меню
(`note`). Пишет посредник запросов сессии бота (bot/lists/msgs/watch) после
удачной отправки или правки; читает он же и такт после полуночи. Все функции
синхронные, в потоке (call).

Привязка снимка к сообщению — только снимка этого чата, живого и ещё никому
не показанного: админ, вставивший в объявление чужую ссылку `list-snap-…`,
ничего не привяжет. Ушедшая из текста ссылка отпускает снимок (`msg` = 0),
не удаляя его: на нём может стоять открытый экран «весь список». Нажатая
«Скрыть» и удаление сообщения снимают запись и его снимки без отметки.

Клавиатура хранится JSON-строкой InlineKeyboardMarkup; «Скрыть» узнаётся по
колбэку `hd` (bot/callbacks.HideCB), кнопки действия — всё остальное. `cap` —
текст записи — подпись к фото или файлу: править её editMessageCaption.
Порядок записей — порядок их появления (как прежде в общей базе)."""
from __future__ import annotations

import json
import logging

from awgbot.render import timeutil

from .._db import COUNTERS, Files
from . import expiry, snaps

log = logging.getLogger("awgbot.db")

HIDE_CB = "hd"


def _buttons(kb: str | None) -> list[dict]:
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
    return any(str(b.get("callback_data") or "") == HIDE_CB for b in _buttons(kb))


def kb_has_action(kb: str | None) -> bool:
    """В клавиатуре есть кнопки кроме «Скрыть» (живое меню, «⏱ Продлить» и т. п.)."""
    return any(str(b.get("callback_data") or "") != HIDE_CB for b in _buttons(kb))


def _parse(raw: str | None) -> dict | None:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("mid") else None


def _write(f: Files, rec: dict) -> None:
    with f.tx(COUNTERS) as c:
        c.execute("INSERT INTO list_msg (chat, mid, body) VALUES (?, ?, ?) "
                  "ON CONFLICT(chat, mid) DO UPDATE SET body = excluded.body",
                  (int(rec["chat"]), int(rec["mid"]), json.dumps(rec, ensure_ascii=False)))


def _delete_many(f: Files, pairs: list[tuple[int, int]]) -> None:
    with f.tx(COUNTERS) as c:
        c.executemany("DELETE FROM list_msg WHERE chat = ? AND mid = ?", [(int(ch), int(m)) for ch, m in pairs])


def get(f: Files, chat: int, mid: int) -> dict | None:
    with f.read() as c:
        row = c.execute("SELECT body FROM list_msg WHERE chat = ? AND mid = ?", (int(chat), int(mid))).fetchone()
    return None if row is None else _parse(row[0])


def all_of(f: Files, chat: int | None = None) -> list[dict]:
    """Записи сообщений — все (такт, снятие на `away`) или одного чата (правка в действии)."""
    where, args = ("WHERE chat = ?", (int(chat),)) if chat is not None else ("", ())
    with f.read() as c:
        rows = c.execute(f"SELECT body FROM list_msg {where} ORDER BY rowid", args).fetchall()
    return [d for d in (_parse(r[0]) for r in rows) if d is not None]


def put(f: Files, chat: int, mid: int, sent: str, html: str, kb: str | None,
        keys: list[str], note: str | None, cap: bool | None = None) -> bool:
    """Отправка или правка: поля — по новому виду сообщения; kb/note/cap None — не
    менялись. Ушедшие ключи отпущены (msg = 0), новые ключи снимков ЭТОГО чата,
    ещё не показанные, привязаны; причин держать запись нет — записи нет.
    True — привязалась новая ссылка (вызывающий правит чат: вытесненные — сейчас)."""
    chat, mid = int(chat), int(mid)
    rec = get(f, chat, mid) or {}
    cap_now = bool(rec.get("cap")) if cap is None else bool(cap)
    old_keys = [str(k) for k in (rec.get("keys") or [])]
    want = []
    for k in keys:
        k = str(k)
        if k and k not in want:
            want.append(k)
    bound = [k for k in old_keys if k in want]
    new_bound = False
    for k in want:
        if k in bound:
            continue
        if snaps.bind(f, k, chat, mid):
            bound.append(k)
            new_bound = True
    for k in old_keys:
        if k not in want:
            snaps.release(f, k, mid)
    kb_now = rec.get("kb", "") if kb is None else str(kb or "")
    note_now = rec.get("note", "") if note is None else str(note or "")
    if not bound and not kb_has_hide(kb_now) and not note_now:
        if rec:
            _delete_many(f, [(chat, mid)])
        return new_bound
    _write(f, {"v": 1, "chat": chat, "mid": mid, "sent": str(rec.get("sent") or sent or ""),
               "kb": kb_now, "keys": bound, "html": str(html or "") if bound else "",
               "note": note_now, "upd": timeutil.now_iso(), **({"cap": True} if cap_now else {})})
    return new_bound


def set_kb(f: Files, chat: int, mid: int, sent: str, kb: str) -> None:
    """Правка одной клавиатуры (кнопки сняты нажатием, итоги обновлений): ключи и
    текст — прежние; «Скрыть» ушла и других причин нет — записи нет."""
    rec = get(f, chat, mid) or {}
    put(f, chat, mid, sent, str(rec.get("html") or ""), kb, [str(k) for k in (rec.get("keys") or [])], None)


def forget(f: Files, chat: int, mid: int, drop_snaps: bool) -> list[str]:
    """Сообщения нет («Скрыть», удаление, «not found»): запись прочь; drop_snaps —
    и его снимки, без отметки, иначе снимки отпущены (msg = 0) и живут до срока.
    Возвращает снятые ключи (строка журнала)."""
    rec = get(f, chat, mid)
    if rec is None:
        return []
    keys = [str(k) for k in (rec.get("keys") or [])]
    with f.tx(COUNTERS) as c:
        c.execute("DELETE FROM list_msg WHERE chat = ? AND mid = ?", (int(chat), int(mid)))
        if drop_snaps and keys:
            c.executemany("DELETE FROM list_snap WHERE key = ?", [(k,) for k in keys])
    if not drop_snaps:
        for k in keys:
            snaps.release(f, k, mid)
    return keys if drop_snaps else []


def final(f: Files, chat: int, mid: int) -> None:
    """Править нечего и не будет (403, прочие 400): запись прочь, отметки остаются."""
    if get(f, chat, mid) is not None:
        _delete_many(f, [(int(chat), int(mid))])


def _due(f: Files, rec: dict, now) -> dict | None:
    """Запись с полями `dead` (ключи, чьи ссылки снять) и `hide` (ряд «Скрыть»
    снять) или None — править нечего."""
    dead = [k for k in (rec.get("keys") or []) if snaps.dead(f, str(k), now)]
    hide = kb_has_hide(rec.get("kb")) and expiry.hide_due(rec, now)
    return {**rec, "dead": dead, "hide": hide} if dead or hide else None


def due(f: Files, now=None, chat: int | None = None) -> list[dict]:
    """Записи к правке: мёртвые ключи и/или «Скрыть» старше HIDE_KEEP_S."""
    now = now or timeutil.now()
    out = []
    for rec in all_of(f, chat):
        d = _due(f, rec, now)
        if d:
            out.append(d)
    return out


def due_one(f: Files, chat: int, mid: int, now=None) -> dict | None:
    """Одна запись к правке (перечитывание под замком чата) или None."""
    rec = get(f, chat, mid)
    return _due(f, rec, now or timeutil.now()) if rec else None


def drop_note(f: Files, chat: int, mid: int) -> None:
    """Указатель меню ушёл с сообщения мимо гашения (/start, человек удалил сам,
    правка до итога не удалась): итог записи больше не нужен — снять; без других
    причин записи нет."""
    rec = get(f, chat, mid)
    if rec and rec.get("note"):
        put(f, chat, mid, str(rec.get("sent") or ""), str(rec.get("html") or ""), None,
            [str(k) for k in (rec.get("keys") or [])], "")


def sweep(f: Files, now=None) -> int:
    """Записи, не менявшиеся дольше TOMB_TTL_S (меню ушло мимо гашения и учёта), —
    прочь; возвращает число снятых."""
    from awgbot.bot.store import listsnap
    now = now or timeutil.now()
    gone = []
    for rec in all_of(f):
        try:
            age = timeutil.elapsed(timeutil.parse_iso(str(rec.get("upd") or rec.get("sent") or "")), now)
        except ValueError:
            age = float("inf")
        if age > listsnap.TOMB_TTL_S:
            gone.append(rec)
    if gone:
        _delete_many(f, [(rec["chat"], rec["mid"]) for rec in gone])
    return len(gone)


def drop_live(f: Files) -> int:
    """Право отвечать ушло резерву: записи сообщений с кнопками действия — прочь
    (бот на резерве правит такие сообщения сам); снимки остаются до срока."""
    gone = [rec for rec in all_of(f) if kb_has_action(rec.get("kb"))]
    if gone:
        _delete_many(f, [(rec["chat"], rec["mid"]) for rec in gone])
    return len(gone)
