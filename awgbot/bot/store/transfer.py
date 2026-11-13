"""transfer.py — часть хранилища бота: перенос следов интерфейса из прежней базы и
выгрузка своих.

До хранилища бота живое меню чатов, служебные сообщения, история меню, снимки
списков и записи сообщений лежали в общей базе (таблица `ui_state` и ключи
состояния `nav_history:<чат>`, `list_snap:…`). Шаг схемы базы выписывает их файлом
переноса рядом с базой; хранилище при первом открытии забирает его к себе одной
транзакцией, ставит отметку `transfer:<имя файла>` и удаляет файл. Повторное
открытие ничего не меняет: отметка есть — файл (если удалить его не удалось)
только удаляется снова. Нечитаемый файл не переносится и не удаляется (отметка с
причиной, строка журнала) — лежит для разбора; следы интерфейса — не данные,
без них бот рисует меню заново.

Вид файла — один и для переноса, и для выгрузки (`export`/`load`), и для файла приёма
(bot/store/intake, common/uihand — там ещё область и момент передачи):

    {"format": "awg-bot-ui/1",
     "ui_state": [{"chat_id": <int>, "nav_message_id": <int | null>,
                   "content_msg_ids": "<JSON-список номеров>" | null}, …],
     "state": {"nav_history:<чат>": "<JSON-список номеров>",
               "list_snap:<ключ>": "<тело снимка или отметки, JSON>",
               "list_snap:m:<чат>:<номер>": "<тело записи сообщения, JSON>", …}}

Строки и значения — дословно как в прежней базе: столбцы `ui_state` как есть,
значения ключей — строки. Перенос не затирает того, что в хранилище уже есть
(чат с меню, ключ снимка, запись сообщения): хранилище новее файла."""
from __future__ import annotations

import json
import logging
import os
import sqlite3

from awgbot.common import uihand
from awgbot.render import timeutil

from . import listsnap

log = logging.getLogger("awgbot.db")

FORMAT = uihand.FORMAT                 # один вид у переноса, выгрузки и файла приёма (common/uihand)
NAV_HISTORY = "nav_history:"
_ALL_TABLES = ("nav", "content", "nav_history", "list_snap", "list_msg")


def _ids(raw) -> list[int]:
    """Номера сообщений из JSON-списка прежней базы; нечитаемое — пусто."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    return [int(i) for i in data if isinstance(i, int) and not isinstance(i, bool)] if isinstance(data, list) else []


def _body_chat(raw: str) -> int:
    try:
        data = json.loads(raw or "{}")
        return int(data.get("chat") or 0) if isinstance(data, dict) else 0
    except (ValueError, TypeError):
        return 0


def check(data) -> str:
    """Почему содержимое — не файл переноса (пусто — годится)."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return "не тот формат"
    if not isinstance(data.get("ui_state", []), list) or not isinstance(data.get("state", {}), dict):
        return "разделы не того вида"
    return ""


def apply(c: sqlite3.Connection, data: dict, *, replace: bool = False) -> dict[str, int]:
    """Записать содержимое в открытую транзакцию; replace — чаты, ключи и записи из
    содержимого заменяют свои (иначе своё остаётся). Возвращает, сколько записей легло."""
    put = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
    n = {"nav": 0, "content": 0, "nav_history": 0, "list_snap": 0, "list_msg": 0}
    for row in data.get("ui_state") or []:
        if not isinstance(row, dict) or not isinstance(row.get("chat_id"), int):
            continue
        chat = int(row["chat_id"])
        have = c.execute("SELECT 1 FROM nav WHERE chat = ?", (chat,)).fetchone() is not None
        if replace or not have:
            c.execute("INSERT OR REPLACE INTO nav (chat, message, at) VALUES (?, ?, NULL)",
                      (chat, row.get("nav_message_id")))
            n["nav"] += 1
        ids = _ids(row.get("content_msg_ids"))
        if replace:
            c.execute("DELETE FROM content WHERE chat = ?", (chat,))
        elif c.execute("SELECT 1 FROM content WHERE chat = ?", (chat,)).fetchone() is not None:
            ids = []
        for mid in ids:
            n["content"] += c.execute("INSERT OR IGNORE INTO content (chat, message) VALUES (?, ?)",
                                      (chat, mid)).rowcount
    for key, raw in sorted((data.get("state") or {}).items()):
        if not isinstance(key, str) or not isinstance(raw, str):
            continue
        if key.startswith(NAV_HISTORY):
            try:
                chat = int(key[len(NAV_HISTORY):])
            except ValueError:
                continue
            if not replace and c.execute("SELECT 1 FROM nav_history WHERE chat = ?", (chat,)).fetchone():
                continue
            c.execute("DELETE FROM nav_history WHERE chat = ?", (chat,))
            ids = list(dict.fromkeys(_ids(raw)))
            c.executemany("INSERT INTO nav_history (chat, seq, message) VALUES (?, ?, ?)",
                          [(chat, i + 1, mid) for i, mid in enumerate(ids)])
            n["nav_history"] += len(ids)
        elif key.startswith(listsnap.MSG_PREFIX):
            chat_s, _, mid_s = key[len(listsnap.MSG_PREFIX):].partition(":")
            try:
                chat, mid = int(chat_s), int(mid_s)
            except ValueError:
                continue
            n["list_msg"] += c.execute(f"{put} INTO list_msg (chat, mid, body) VALUES (?, ?, ?)",
                                       (chat, mid, raw)).rowcount
        elif key.startswith(listsnap.PREFIX) and ":" not in key[len(listsnap.PREFIX):]:
            n["list_snap"] += c.execute(f"{put} INTO list_snap (key, chat, body) VALUES (?, ?, ?)",
                                        (key[len(listsnap.PREFIX):], _body_chat(raw), raw)).rowcount
    return n


def apply_scope(c: sqlite3.Connection, data: dict, scope: str) -> dict[str, int]:
    """Записать содержимое файла приёма (common/uihand) в открытую транзакцию: `menus` —
    меню и служебные сообщения всех чатов становятся ровно такими, как в содержимом,
    его ключи заменяют свои; `all` — всё прежнее прочь, хранилище — ровно содержимое."""
    if scope not in uihand.SCOPES:
        raise ValueError(f"не та область приёма: {scope!r}")
    for table in (("nav", "content") if scope == uihand.MENUS else _ALL_TABLES):
        c.execute(f"DELETE FROM {table}")
    return apply(c, data, replace=True)


def take(c: sqlite3.Connection, path: str) -> None:
    """Забрать файл переноса, если он есть (зовёт хранилище при каждом открытии, под замком)."""
    if not os.path.exists(path):
        return
    mark = "transfer:" + os.path.basename(path)
    if c.execute("SELECT 1 FROM meta WHERE key = ?", (mark,)).fetchone() is None:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            why = check(data)
        except (OSError, ValueError) as e:
            data, why = None, str(e)
        c.execute("BEGIN IMMEDIATE")
        try:
            if why:
                c.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (mark, f"bad: {why}"))
            else:
                n = apply(c, data)
                c.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (mark, timeutil.now_iso()))
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")
        if why:
            log.error("ui: файл переноса %s не прочитан (%s) — оставлен для разбора, меню чатов бот нарисует заново",
                      path, why)
            return
        log.info("ui: перенесено из %s — меню %d, служебных %d, истории %d, снимков %d, записей сообщений %d",
                 path, n["nav"], n["content"], n["nav_history"], n["list_snap"], n["list_msg"])
    elif str(c.execute("SELECT value FROM meta WHERE key = ?", (mark,)).fetchone()[0]).startswith("bad:"):
        return
    try:
        os.unlink(path)
    except OSError as e:
        log.warning("ui: файл переноса %s не удалён: %s", path, e)


def export(c: sqlite3.Connection, *, full: bool = False) -> dict:
    """Содержимое хранилища видом файла переноса. Без full — то, что прежде ехало
    гостю в пакете резерва: живое меню и служебные сообщения чатов (`ui_state`);
    full — всё, с историей меню, снимками и записями сообщений."""
    chats = sorted({r[0] for r in c.execute("SELECT chat FROM nav UNION SELECT chat FROM content")})
    rows = []
    for chat in chats:
        nav = c.execute("SELECT message FROM nav WHERE chat = ?", (chat,)).fetchone()
        ids = [r[0] for r in c.execute("SELECT message FROM content WHERE chat = ? ORDER BY rowid", (chat,))]
        rows.append({"chat_id": chat, "nav_message_id": nav[0] if nav else None,
                     "content_msg_ids": json.dumps(ids) if ids else None})
    state: dict[str, str] = {}
    if full:
        for chat in sorted({r[0] for r in c.execute("SELECT chat FROM nav_history")}):
            ids = [r[0] for r in c.execute("SELECT message FROM nav_history WHERE chat = ? ORDER BY seq", (chat,))]
            state[f"{NAV_HISTORY}{chat}"] = json.dumps(ids)
        for key, body in c.execute("SELECT key, body FROM list_snap ORDER BY rowid"):
            state[listsnap.PREFIX + str(key)] = str(body)
        for chat, mid, body in c.execute("SELECT chat, mid, body FROM list_msg ORDER BY rowid"):
            state[f"{listsnap.MSG_PREFIX}{chat}:{mid}"] = str(body)
    return {"format": FORMAT, "ui_state": rows, "state": state}
