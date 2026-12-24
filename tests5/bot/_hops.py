"""Счёт заходов в базу бота и транзакций записи — сторож от возврата лишних скачков в поток и коммитов на диск.

Заход — вызов `Db.run` (скачок в поток и обратно); транзакция записи — начатая `BEGIN IMMEDIATE` или отложенная, в
которой была запись, по трассе запросов sqlite самого соединения базы.
"""
from __future__ import annotations

from typing import Any

from awgbot.bot.store import Db

_WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE")


class Hops:
    def __init__(self, db: Db, monkeypatch: Any) -> None:
        self.runs: list[str] = []
        self._sql: list[str] = []
        real = db.run

        async def run(fn: Any, *args: Any, **kw: Any) -> Any:
            self.runs.append(fn.__name__)
            return await real(fn, *args, **kw)
        monkeypatch.setattr(db, "run", run)
        db._con.set_trace_callback(self._sql.append)

    def clear(self) -> None:
        self.runs.clear()
        self._sql.clear()

    def writes(self) -> int:
        """Зафиксированные транзакции записи с последнего `clear`."""
        n, open_, wrote = 0, False, False
        for q in self._sql:
            head = q.split(None, 1)[0].upper() if q.strip() else ""
            if head == "BEGIN":
                open_, wrote = True, "IMMEDIATE" in q.upper()
            elif head in ("COMMIT", "ROLLBACK"):
                n += int(open_ and wrote and head == "COMMIT")
                open_ = False
            elif head in _WRITES:
                wrote = True
        return n
