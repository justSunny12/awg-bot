"""intake.py — часть хранилища бота: файл приёма следов интерфейса от другого хранилища.

Кто передаёт следы (пакет резерва гостю, снимок гостя основе при возврате,
восстановление резервной копии), кладёт рядом с базой файл приёма (common/uihand);
хранилище забирает его при каждом открытии, если он есть, одной транзакцией по его
области (transfer.apply_scope) и удаляет. Повтор того же файла (удаление не дошло до
диска) не применяется второй раз: отметка `intake:<отпечаток содержимого>` в meta —
той же транзакцией. Подписчиков коммита приём не зовёт: прежде эти следы ложились в
базу вместе с ней (реплика, слияние, подмена базы), а не правкой бота.

Нечитаемый файл не применяется: он откладывается рядом с суффиксом `.bad` для разбора
(строка журнала) — иначе каждое открытие читало бы его и писало ту же строку."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3

from awgbot.common import uihand
from awgbot.render import timeutil

from . import transfer

log = logging.getLogger("awgbot.db")

BAD_SUFFIX = ".bad"


def _check(data) -> str:
    why = transfer.check(data)
    if why:
        return why
    return "" if data.get("scope") in uihand.SCOPES else "не та область приёма"


def _aside(path: str, why: str) -> None:
    log.error("ui: файл приёма %s не прочитан (%s) — отложен для разбора, меню чатов бот нарисует заново", path, why)
    try:
        os.replace(path, path + BAD_SUFFIX)
    except OSError as e:
        log.warning("ui: файл приёма %s не отложен: %s", path, e)


def take(c: sqlite3.Connection, path: str) -> None:
    """Забрать файл приёма, если он есть (зовёт хранилище при каждом открытии, под замком)."""
    if not os.path.exists(path):
        return
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        log.warning("ui: файл приёма %s не прочитан: %s", path, e)
        return
    mark = "intake:" + hashlib.sha256(raw).hexdigest()
    if c.execute("SELECT 1 FROM meta WHERE key = ?", (mark,)).fetchone() is None:
        try:
            data = json.loads(raw.decode("utf-8"))
            why = _check(data)
        except (ValueError, UnicodeDecodeError) as e:
            data, why = None, str(e)
        if why:
            _aside(path, why)
            return
        c.execute("BEGIN IMMEDIATE")
        try:
            n = transfer.apply_scope(c, data, str(data["scope"]))
            c.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (mark, timeutil.now_iso()))
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")
        log.info("ui: принято из %s (%s) — меню %d, служебных %d, истории %d, снимков %d, записей сообщений %d",
                 path, data["scope"], n["nav"], n["content"], n["nav_history"], n["list_snap"], n["list_msg"])
    try:
        os.unlink(path)
    except OSError as e:
        log.warning("ui: файл приёма %s не удалён: %s", path, e)
