"""Идентичность в файле базы — для тестов слияния: итог слияния, копия и реплика
лежат файлами, `Database` над ними тест не открывает (ядро поставило бы на
соединение триггеры журнала). Чей у профиля Telegram-аккаунт, читает слой базы по
соединению (`Database.client_tgs`); жив ли код — строка кодов с целью.

Цель — путь к файлу или открытое соединение `sqlite3`.
"""
from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from typing import Iterator, Optional

from awgbot.infra.db import Database


@contextlib.contextmanager
def _con(target) -> Iterator[sqlite3.Connection]:
    if isinstance(target, sqlite3.Connection):
        yield target
        return
    assert isinstance(target, (str, Path)), f"не файл базы и не соединение: {type(target).__name__}"
    con = sqlite3.connect(str(target))
    try:
        yield con
    finally:
        con.close()


def tg_of(target, client_id: int) -> Optional[int]:
    """Telegram-аккаунт профиля (None — не привязан или профиля нет)."""
    with _con(target) as con:
        return Database.client_tgs(con).get(int(client_id), (None, None))[0]


def profile_of_tg(target, tg_id: int) -> Optional[int]:
    """Профиль, привязанный к Telegram-аккаунту (None — такого нет)."""
    with _con(target) as con:
        return next((cid for cid, (tg, _name) in Database.client_tgs(con).items() if tg == int(tg_id)), None)


def code_alive(target, purpose: str, target_id: int) -> bool:
    """У профиля (`profile`) или устройства (`holder`) есть непогашенный код."""
    with _con(target) as con:
        return con.execute("SELECT 1 FROM claims WHERE purpose = ? AND target_id = ?",
                           (purpose, int(target_id))).fetchone() is not None
