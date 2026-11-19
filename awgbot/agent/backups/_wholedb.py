"""_wholedb.py — модуль backups как оператор всей базы: единственное место модуля, где ключи состояния
читаются и пишутся функциями шва по соединению (`kernel.state.get(con, …)`), а не своим `State`.

Кому это нужно: снимку базы для копии (что в копию не идёт — ровно по реестру владения), плану
восстановления (линия базы копии и текущей, журнал снятых слотов) и слиянию возврата с резерва (белый
список ключей реплики, отметка слитого эпизода той же транзакцией). Перечни ключей, семейств и таблиц —
из реестра владения (`proto/owners.toml`), рукописных перечней здесь нет.
"""
from __future__ import annotations

import sqlite3
from typing import Final

from awgbot.agent.kernel import state as _state
from awgbot.proto import owners

Con = sqlite3.Connection

DB_LINE: Final = "db_line"                 # линия базы (ключ ядра): та же — тот же сервер или его продолжение
REMOVED: Final = "gw_removed"              # журнал снятых слотов (ключ слотов): слот снят после копии


def get(con: Con, key: str, *, schema: str = "") -> str | None:
    return _state.get(con, key, schema=schema)


def put(con: Con, key: str, value: str | None) -> None:
    """Записать ключ; `None` — ключ прочь."""
    if value is None:
        _state.delete(con, key)
    else:
        _state.put(con, key, value)


def probe(con: Con, *, schema: str = "") -> None:
    """Таблицы состояния читаются; не база или чужая схема — ошибка sqlite3."""
    _state.probe(con, schema=schema)


def strip_out(con: Con) -> None:
    """Что в копию не идёт — ровно по реестру владения (`backup = "out"`): ключи состояния, семейства
    ключей и таблицы. Пакет второй стороны и стороны линков её шлюзов, эпоха и журнал данных пары,
    кворум (закрытые ключи зондов), очередь событий и исходы действий — о живом процессе и чужих данных;
    восстановленный сервер собирает их заново. Транзакцию коммитит вызывающий."""
    reg = owners.load()
    for t in _state.tables():
        try:
            keys = [str(r[0]) for r in con.execute(f"SELECT key FROM {t.ref()}")]
        except sqlite3.OperationalError:               # таблицы нет в этой роли сборки
            continue
        # ключ судится записью своей таблицы: короткое имя бывает у нескольких (`seen` модулей шлюза)
        out = [k for k in keys if (rec := reg.find_state(k, table=t.name)) is not None and rec.backup == "out"]
        con.executemany(f"DELETE FROM {t.ref()} WHERE key = ?", [(k,) for k in out])
    for prefix in reg.state_prefixes(backup="out"):
        _state.delete_prefix(con, prefix)
    for table in reg.tables("backup", "out"):
        try:
            con.execute(f"DELETE FROM {table}")
        except sqlite3.OperationalError:               # таблицы нет в этой роли сборки
            pass


__all__ = ["Con", "DB_LINE", "REMOVED", "get", "probe", "put", "strip_out"]
