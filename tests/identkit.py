"""Идентичность профилей и устройств в тестах: привязка Telegram, код
приглашения, код передачи устройства.

Где база держит Telegram-аккаунт профиля и живые коды — знает слой базы
(`awgbot/infra/db`) и этот модуль; тест спрашивает и пишет через него, а не
своим SQL по таблицам. Смена хранения правит здесь одно место, а не каждый
тест.

Аккаунт человека — привязка `telegram` участника профиля (основная — старейшая);
коды лежат хэшами, поэтому прочитать код из базы нельзя: код известен только
ответу, который его выпустил. Тест спрашивает «есть ли живой код» и «открывает
ли этот код эту цель».

Цель — любая из баз теста: `Services` (берётся `.db`), `Database`, открытое
соединение `sqlite3` или путь к файлу базы (копия, результат слияния).

    bind_telegram(services, cid, 7100, name="Вера", username="vera")
    assert not invite_live(copy_db, cid), "погашенный код ожил"
"""
from __future__ import annotations

import contextlib
import hashlib
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from awgbot.infra.db.schema import _CLIENTS_V

_UNSET: Any = object()
_STORE_TZ = timezone(timedelta(hours=3))               # пояс хранения моментов базы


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
            con.execute("PRAGMA foreign_keys = ON")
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


def _sha(code: str) -> str:
    return hashlib.sha256(str(code).encode("utf-8")).hexdigest()


# ── Telegram ─────────────────────────────────────────────────────────────────

def _gc(con: sqlite3.Connection, pid) -> None:
    """Участник без профиля и без ролей уходит со своими привязками — как у слоя базы."""
    if pid is None:
        return
    if con.execute("SELECT 1 FROM clients WHERE participant_id = ?", (pid,)).fetchone() is None \
            and con.execute("SELECT 1 FROM participant_roles WHERE participant_id = ?", (pid,)).fetchone() is None:
        con.execute("DELETE FROM identities WHERE participant_id = ?", (pid,))
        con.execute("DELETE FROM participants WHERE id = ?", (pid,))


def _bind_on(con: sqlite3.Connection, client_id: int, tg_id: Optional[int], label: dict) -> None:
    """Запись на соединении (копия, файл): тот же смысл, что у слоя базы, — профилю
    участник с этим аккаунтом (уже есть — он, нет — новый), прежний ни с чем — прочь."""
    row = con.execute("SELECT participant_id FROM clients WHERE id = ?", (int(client_id),)).fetchone()
    if row is None:
        return
    old, new = row[0], None
    if tg_id is not None:
        got = con.execute("SELECT participant_id FROM identities WHERE provider = 'telegram' AND subject = ?",
                          (str(int(tg_id)),)).fetchone()
        if got is not None:
            new = int(got[0])
        else:
            at = datetime.now(_STORE_TZ).isoformat(timespec="seconds")
            new = int(con.execute("INSERT INTO participants (name, created_at) VALUES ('', ?)", (at,)).lastrowid)
            con.execute("INSERT INTO identities (participant_id, provider, subject, label, handle, seen_at, "
                        "created_at) VALUES (?, 'telegram', ?, '', '', NULL, ?)", (new, str(int(tg_id)), at))
    if new != old:
        con.execute("UPDATE clients SET participant_id = ? WHERE id = ?", (new, int(client_id)))
        _gc(con, old)
    if label:
        main = con.execute("SELECT MIN(i.id) FROM clients c JOIN identities i ON i.participant_id = c.participant_id "
                           "AND i.provider = 'telegram' WHERE c.id = ?", (int(client_id),)).fetchone()
        if main is None or main[0] is None:
            return
        cols = {"tg_name": "label", "tg_username": "handle", "tg_name_at": "seen_at"}
        sets = ", ".join(f"{cols[k]} = ?" for k in label)
        con.execute(f"UPDATE identities SET {sets} WHERE id = ?", (*label.values(), int(main[0])))


def bind_telegram(target, client_id: int, tg_id: Optional[int], *, name: Optional[str] = None,
                  username: Optional[str] = None, seen_at: Optional[str] = _UNSET) -> None:
    """Привязать профиль к Telegram-аккаунту; `name` и `username` — имя и
    @имя аккаунта, `seen_at` — когда они сверены (не передан — не меняется).
    `tg_id=None` снимает привязку."""
    label: dict = {}
    if name is not None:
        label["tg_name"] = name
    if username is not None:
        label["tg_username"] = username
    if seen_at is not _UNSET:
        label["tg_name_at"] = seen_at
    db = _database(target)
    if db is not None:
        db.update_client_fields(int(client_id), tg_id=tg_id, **label)   # тем же путём, что продукт: триггеры и крючки
        return
    with _conn(target) as con:
        _bind_on(con, client_id, tg_id, label)


def unbind_telegram(target, client_id: int) -> None:
    """Профиль без Telegram-аккаунта."""
    bind_telegram(target, client_id, None)


def tg_of(target, client_id: int) -> Optional[int]:
    """Telegram-аккаунт профиля (None — не привязан или профиля нет)."""
    v = _one(target, f"SELECT c.tg_id FROM {_CLIENTS_V} c WHERE c.id = ?", (int(client_id),))
    return int(v) if v is not None else None


def tg_label_of(target, client_id: int) -> Optional[str]:
    """Имя Telegram-аккаунта на профиле (None — профиля нет)."""
    return _one(target, f"SELECT c.tg_name FROM {_CLIENTS_V} c WHERE c.id = ?", (int(client_id),))


def profile_of_tg(target, tg_id: int) -> Optional[int]:
    """Профиль, привязанный к Telegram-аккаунту (None — такого нет)."""
    v = _one(target, f"SELECT c.id FROM {_CLIENTS_V} c WHERE c.tg_id = ?", (int(tg_id),))
    return int(v) if v is not None else None


# ── коды ─────────────────────────────────────────────────────────────────────

def _live(target, purpose: str, target_id: int) -> bool:
    return _one(target, "SELECT 1 FROM claims WHERE purpose = ? AND target_id = ?", (purpose, int(target_id))) is not None


def invite_live(target, client_id: int) -> bool:
    """У профиля есть живой код приглашения (False — принят, погашен или не выдан)."""
    return _live(target, "profile", client_id)


def handover_live(target, device_id: int) -> bool:
    """У устройства есть ожидающий код передачи (False — передачи нет или код принят)."""
    return _live(target, "holder", device_id)


def invite_opens(target, code: str, client_id: int) -> bool:
    """Код приглашения `code` открывает именно этот профиль, и профиль ещё ждёт —
    тот же вопрос, что задаёт активация."""
    db = _database(target)
    if db is not None:
        found = db.get_client_by_invite(code)
        return found is not None and int(found.id) == int(client_id)
    return _one(target, "SELECT 1 FROM claims k JOIN clients c ON c.id = k.target_id WHERE k.code_sha256 = ? "
                "AND k.purpose = 'profile' AND c.id = ? AND c.activation_status = 'pending'",
                (_sha(code), int(client_id))) is not None


def handover_opens(target, code: str, device_id: int) -> bool:
    """Код передачи `code` открывает именно это устройство."""
    db = _database(target)
    if db is not None:
        found = db.get_device_by_friend_code(code)
        return found is not None and int(found.id) == int(device_id)
    return _one(target, "SELECT 1 FROM claims WHERE code_sha256 = ? AND purpose = 'holder' AND target_id = ?",
                (_sha(code), int(device_id))) is not None
