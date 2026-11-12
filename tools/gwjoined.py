"""
tools/gwjoined.py — подключён ли шлюз: признак для `awg-bot reconfigure` шлюза без
токена бота.

    python -m tools.gwjoined

Подключён — в базе агента шлюза есть участник-администратор: его называет
сопряжение (верный код на сервере AWG) и принятый раздел документа, а не токен
бота — шлюз без бота токена не имеет вовсе. Код 0 — подключён; 1 — нет (базы
нет или администратора в ней нет); 2 — не узнать (база не открылась, таблиц
идентичности в ней нет), причина — строкой в stderr.

Базу читает только на чтение и без слоя базы: служба может работать рядом, а
перенастройка не должна ни писать в базу, ни заводить её файл.
"""
from __future__ import annotations

import sqlite3
import sys

RC_JOINED, RC_NOT, RC_UNKNOWN = 0, 1, 2


class _ReadOnly:
    """Ядро над одним соединением только на чтение — хранилищу идентичности (оно
    берёт у ядра только соединение)."""

    def __init__(self, con: sqlite3.Connection) -> None:
        self._con = con

    def conn(self) -> sqlite3.Connection:
        return self._con


def main(argv: list[str] | None = None) -> int:
    from awgbot.common import config
    path = config.DB_PATH
    if not path.is_file():
        return RC_NOT
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as e:
        print(f"база агента не открылась: {e}", file=sys.stderr)
        return RC_UNKNOWN
    try:
        con.row_factory = sqlite3.Row
        from awgbot.agent.identity.store import Store
        holder = Store(_ReadOnly(con)).holder("admin")   # type: ignore[arg-type]
    except sqlite3.Error as e:
        print(f"база агента не прочиталась: {e}", file=sys.stderr)
        return RC_UNKNOWN
    finally:
        con.close()
    return RC_JOINED if holder is not None else RC_NOT


if __name__ == "__main__":
    sys.exit(main())
