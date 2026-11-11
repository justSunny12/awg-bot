"""Идентичность профилей и устройств в тестах: привязка Telegram, код
приглашения, код передачи устройства.

Где база держит Telegram-аккаунт профиля и открытые коды — знает слой базы
(`awgbot/infra/db`) и этот модуль; тест спрашивает и пишет через него, а не
своим SQL по колонкам. Смена хранения правит здесь одно место, а не каждый
тест.

Цель — любая из баз теста: `Services` (берётся `.db`), `Database`, открытое
соединение `sqlite3` или путь к файлу базы (копия, результат слияния).

    bind_telegram(services, cid, 7100, name="Вера", username="vera")
    assert invite_of(copy_db, cid) is None, "погашенный код ожил"
"""
from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from typing import Any, Iterator, Optional

_UNSET: Any = object()


def _database(target):
    db = getattr(target, "db", None)
    if db is not None and hasattr(db, "update_client_fields"):
        return db
    return target if hasattr(target, "update_client_fields") else None


@contextlib.contextmanager
def _conn(target) -> Iterator[sqlite3.Connection]:
    """Соединение для чтения и записи: у `Database` — его собственное (запись
    идёт его транзакцией), у пути — своё на время вызова."""
    if isinstance(target, sqlite3.Connection):
        yield target
        return
    if isinstance(target, (str, Path)):
        con = sqlite3.connect(str(target))
        try:
            yield con
            con.commit()
        finally:
            con.close()
        return
    db = _database(target)
    if db is None:
        raise TypeError(f"identkit: не база — {type(target).__name__}")
    yield db._connection()


def _one(target, sql: str, args: tuple):
    with _conn(target) as con:
        row = con.execute(sql, args).fetchone()
    return row[0] if row else None


# ── Telegram ─────────────────────────────────────────────────────────────────

def bind_telegram(target, client_id: int, tg_id: Optional[int], *, name: Optional[str] = None,
                  username: Optional[str] = None, seen_at: Optional[str] = _UNSET) -> None:
    """Привязать профиль к Telegram-аккаунту; `name` и `username` — имя и
    @имя аккаунта, `seen_at` — когда они сверены (не передан — не меняется).
    `tg_id=None` снимает привязку."""
    fields: dict = {"tg_id": tg_id}
    if name is not None:
        fields["tg_name"] = name
    if username is not None:
        fields["tg_username"] = username
    if seen_at is not _UNSET:
        fields["tg_name_at"] = seen_at
    db = _database(target)
    if db is not None:
        db.update_client_fields(int(client_id), **fields)      # тем же путём, что продукт: триггеры и крючки
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    with _conn(target) as con:
        con.execute(f"UPDATE clients SET {sets} WHERE id = ?", (*fields.values(), int(client_id)))


def unbind_telegram(target, client_id: int) -> None:
    """Профиль без Telegram-аккаунта."""
    bind_telegram(target, client_id, None)


def tg_of(target, client_id: int) -> Optional[int]:
    """Telegram-аккаунт профиля (None — не привязан или профиля нет)."""
    v = _one(target, "SELECT tg_id FROM clients WHERE id = ?", (int(client_id),))
    return int(v) if v is not None else None


def tg_label_of(target, client_id: int) -> Optional[str]:
    """Имя Telegram-аккаунта на профиле (None — профиля нет)."""
    return _one(target, "SELECT tg_name FROM clients WHERE id = ?", (int(client_id),))


def profile_of_tg(target, tg_id: int) -> Optional[int]:
    """Профиль, привязанный к Telegram-аккаунту (None — такого нет)."""
    v = _one(target, "SELECT id FROM clients WHERE tg_id = ?", (int(tg_id),))
    return int(v) if v is not None else None


# ── коды ─────────────────────────────────────────────────────────────────────

def invite_of(target, client_id: int) -> Optional[str]:
    """Код приглашения профиля (None — кода нет: принят или не выдан)."""
    return _one(target, "SELECT invite_code FROM clients WHERE id = ?", (int(client_id),))


def handover_of(target, device_id: int) -> Optional[str]:
    """Код передачи устройства, ждущий принятия (None — передачи нет или код принят)."""
    return _one(target, "SELECT friend_code FROM device_friend WHERE device_id = ? AND friend_status = 'pending'",
                (int(device_id),))
