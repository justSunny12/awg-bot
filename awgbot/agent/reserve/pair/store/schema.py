"""schema.py — таблицы строки пары и месячного итога трафика через второй сервер.

Имена `reserve_peer` и `reserve_traffic_monthly` стоят литералом только в пакете `pair/store`: здесь (создание) и
в запросах `store.py`. Обе таблицы — класс «местное»: журналом пары не едут, ссылок на таблицы решений у них нет.

`reserve_traffic_monthly` — те же колонки, что в 4.2.x (`month`, `dir`, `rx`, `tx`, `archived_at`): программа
переноса кладёт её строки как есть. Строка пары с выпуском не переносится (пару подключают заново), поэтому её
колонки — по типу `Peer`: роль в линке — словом, администратора второго сервера в строке нет (его роль ведёт
`identity`).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.schema import Table

RESERVE_PEER: Final = Table("reserve_peer", ("""
CREATE TABLE reserve_peer (
    id            INTEGER PRIMARY KEY,
    name          TEXT    NOT NULL DEFAULT '',     -- имя второго сервера, как он его назвал
    host          TEXT    NOT NULL,                -- его собственный адрес для пользователей (имя или адрес)
    pair_if       TEXT    NOT NULL,                -- интерфейс линка пары
    pair_cidr     TEXT    NOT NULL,                -- /30 линка: принявший — первый хост, пригласивший — второй
    pair_port     INTEGER NOT NULL,                -- свой порт линка
    peer_port     INTEGER NOT NULL,                -- порт линка второй стороны
    role          TEXT    NOT NULL CHECK (role IN ('inviter', 'acceptor')),   -- пригласивший слушает канал пары
    bot_username  TEXT    NOT NULL DEFAULT '',     -- имя бота второго сервера без «@»
    created_at    TEXT    NOT NULL
)""",))

RESERVE_TRAFFIC_MONTHLY: Final = Table("reserve_traffic_monthly", ("""
CREATE TABLE reserve_traffic_monthly (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    month         TEXT    NOT NULL,                -- «ГГГГ-ММ» по поясу показа
    dir           TEXT    NOT NULL,                -- out — мои пользователи у второго сервера; in — его у меня
    rx            INTEGER NOT NULL DEFAULT 0,
    tx            INTEGER NOT NULL DEFAULT 0,
    archived_at   TEXT    NOT NULL
)""", """
CREATE UNIQUE INDEX reserve_traffic_monthly_month_dir ON reserve_traffic_monthly(month, dir)"""))

TABLES: Final = (RESERVE_PEER, RESERVE_TRAFFIC_MONTHLY)

__all__ = ["RESERVE_PEER", "RESERVE_TRAFFIC_MONTHLY", "TABLES"]
