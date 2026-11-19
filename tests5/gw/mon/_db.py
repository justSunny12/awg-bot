"""Записи мимо модуля `gw.mon` для тестов транзакций такта: сосед пишет через ядро в потоке такта, другой поток —
вторым соединением без ожидания замка (как слово канала или действие бота). Таблица — самого теста."""
from __future__ import annotations

import sqlite3
import threading

from tests5.kit import Stand

SCRATCH = "t_test_other_writer"                  # таблица самого теста: в неё пишут «другой поток» и «сосед»


def scratch(st: Stand) -> None:
    """Таблица теста для записей мимо модуля (до такта)."""
    conn = sqlite3.connect(str(st.kernel.path), timeout=0, isolation_level=None)
    try:
        conn.execute(f"CREATE TABLE IF NOT EXISTS {SCRATCH} (who TEXT)")
    finally:
        conn.close()


def neighbour_write(st: Stand, who: str) -> None:
    """Сосед пишет свои факты через ядро в потоке такта (как `gw.host.observed`)."""
    with st.kernel.tx() as cur:
        cur.execute(f"INSERT INTO {SCRATCH} (who) VALUES (?)", (who,))


def other_write(st: Stand, who: str) -> str:
    """Запись другого потока вторым соединением без ожидания замка (как слово канала или действие бота): пусто —
    записалось, иначе — текст отказа базы. Поток дожидается своего конца (срок `join` — предел провала)."""
    box: dict[str, str] = {}

    def run() -> None:
        conn = sqlite3.connect(str(st.kernel.path), timeout=0, isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(f"INSERT INTO {SCRATCH} (who) VALUES (?)", (who,))
            conn.execute("COMMIT")
            box["error"] = ""
        except sqlite3.Error as e:
            box["error"] = str(e) or type(e).__name__
        finally:
            conn.close()

    t = threading.Thread(target=run)
    t.start()
    t.join(10)
    return box.get("error", "поток записи не кончился")


__all__ = ["SCRATCH", "neighbour_write", "other_write", "scratch"]
