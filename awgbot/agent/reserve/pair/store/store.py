"""store.py — строка пары и месячный итог трафика через второй сервер: запросы над ядром (`PairStore`).

Записи строки пары — только курсором вызывающего: строка меняется той же фиксацией, что строка автомата `pair`
и роль администратора второго сервера, поэтому своей транзакции здесь нет. Итог месяца без курсора пишется своей
транзакцией под именем модуля. Чтения без курсора идут соединением потока и ничего не фиксируют.

Моменты записи ставит сам запрос — часами хоста в поясе хранения, той же формой, что `kernel.clock.Clock.moment`
(«2026-11-05T14:05:00+03:00»): часов у хранилища нет, а момент обязан лечь той же строкой, что и запись.

Таблица строки пары может отсутствовать (база роли без резерва): это узнаётся сверкой `sqlite_master`, а не по
тексту ошибки базы, и читается как «пары нет».
"""
from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Final, cast

from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.model import PeerName
from awgbot.agent.reserve.pair.store.model import Addrs, Dir, Month, MonthRow, Peer, PeerPut, Role
from awgbot.agent.wire.pair.words import pair_hosts
from awgbot.proto.types import Addr4, Bytes, IfName, Moment, Net4, Port

OWNER: Final = "reserve"                     # имя модуля в рамке транзакции (`Commit.owners`)


def _now_sql() -> str:
    """Выражение SQL «сейчас» в поясе хранения со смещением — из `STORE_TZ`, чтобы пояс не жил в двух местах."""
    off = STORE_TZ.utcoffset(None) or timedelta(0)
    minutes = int(off.total_seconds()) // 60
    sign = "+" if minutes >= 0 else "-"
    hh, mm = divmod(abs(minutes), 60)
    return (f"strftime('%Y-%m-%dT%H:%M:%S', 'now', '{sign}{abs(minutes)} minutes') "
            f"|| '{sign}{hh:02d}:{mm:02d}'")


NOW: Final = _now_sql()

_PEER_COLS: Final = "name, host, pair_if, pair_cidr, pair_port, peer_port, role, bot_username, created_at"
_ROLES: Final = ("inviter", "acceptor")
# поле правки строки пары → колонка
_PUT_COLS: Final = (("name", "name"), ("host", "host"), ("bot", "bot_username"), ("peer_port", "peer_port"))


def _peer(row: sqlite3.Row | tuple[object, ...]) -> Peer:
    role = str(row[6])
    if role not in _ROLES:
        raise ValueError(f"роль строки пары не из перечня: {role!r}")
    return Peer(name=PeerName(str(row[0])), host=str(row[1]), link=IfName(str(row[2])), cidr=Net4(str(row[3])),
                pair_port=Port(int(cast(int, row[4]))), peer_port=Port(int(cast(int, row[5]))),
                role=cast(Role, role), bot=str(row[7]), created=Moment(str(row[8])))


def _month(row: sqlite3.Row | tuple[object, ...]) -> MonthRow:
    return MonthRow(month=str(row[0]), dir=cast(Dir, str(row[1])), rx=Bytes(int(cast(int, row[2]))),
                    tx=Bytes(int(cast(int, row[3]))), at=Moment(str(row[4])))


class Store:
    """Хранилище подпакета: строка пары (`reserve_peer`) и итог трафика по месяцам (`reserve_traffic_monthly`)."""

    def __init__(self, kernel: Kernel) -> None:
        self._kernel: Final = kernel

    # ── служебное ────────────────────────────────────────────────────────────
    def _con(self, cur: sqlite3.Cursor | None) -> sqlite3.Cursor | sqlite3.Connection:
        return cur if cur is not None else self._kernel.conn()

    @staticmethod
    def _has_table(con: sqlite3.Cursor | sqlite3.Connection) -> bool:
        return con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'reserve_peer'"
                           ).fetchone() is not None

    # ── строка пары ──────────────────────────────────────────────────────────
    def peer(self, cur: sqlite3.Cursor | None = None) -> Peer | None:
        con = self._con(cur)
        if not self._has_table(con):
            return None
        row = con.execute(f"SELECT {_PEER_COLS} FROM reserve_peer ORDER BY id LIMIT 1").fetchone()
        return None if row is None else _peer(row)

    def peer_new(self, cur: sqlite3.Cursor, *, name: PeerName, host: str, link: IfName, cidr: Net4, pair_port: Port,
                 peer_port: Port, role: Role, bot: str) -> Peer:
        if role not in _ROLES:
            raise ValueError(f"роль строки пары не из перечня: {role!r}")
        cur.execute("DELETE FROM reserve_peer")
        cur.execute(f"INSERT INTO reserve_peer ({_PEER_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, {NOW})",
                    (str(name), str(host), str(link), str(cidr), int(pair_port), int(peer_port), str(role), str(bot)))
        row = cur.execute(f"SELECT {_PEER_COLS} FROM reserve_peer WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _peer(row)

    def peer_put(self, cur: sqlite3.Cursor, put: PeerPut) -> bool:
        now = self.peer(cur)
        if now is None:
            return False                     # позднее слово после удаления пары строку не заводит
        have = {"name": now.name, "host": now.host, "bot": now.bot, "peer_port": int(now.peer_port)}
        sets: list[str] = []
        args: list[object] = []
        for field, col in _PUT_COLS:
            value = getattr(put, field)
            if value is None:
                continue
            value = int(value) if field == "peer_port" else str(value)
            if value == have[field]:
                continue
            sets.append(f"{col} = ?")
            args.append(value)
        if not sets:
            return False
        cur.execute(f"UPDATE reserve_peer SET {', '.join(sets)}", tuple(args))
        return True

    def peer_drop(self, cur: sqlite3.Cursor) -> bool:
        if not self._has_table(cur):
            return False
        cur.execute("DELETE FROM reserve_peer")
        return int(cur.rowcount) > 0

    # ── удобные чтения строки ────────────────────────────────────────────────
    def paired(self) -> bool:
        con = self._kernel.conn()
        return self._has_table(con) and con.execute("SELECT 1 FROM reserve_peer LIMIT 1").fetchone() is not None

    def peer_name(self) -> PeerName:
        p = self.peer()
        return PeerName("") if p is None else p.name

    def link(self) -> IfName | None:
        p = self.peer()
        return None if p is None else p.link

    def addrs(self) -> Addrs | None:
        p = self.peer()
        if p is None:
            return None
        acceptor, inviter = pair_hosts(str(p.cidr))
        if not acceptor or not inviter:
            return None
        mine, theirs = (inviter, acceptor) if p.role == "inviter" else (acceptor, inviter)
        return Addrs(self4=Addr4(mine), peer4=Addr4(theirs))

    def peer4(self) -> Addr4 | None:
        a = self.addrs()
        return None if a is None else a.peer4

    def self4(self) -> Addr4 | None:
        a = self.addrs()
        return None if a is None else a.self4

    # ── итог трафика через второй сервер по месяцам ──────────────────────────
    def month_put(self, cur: sqlite3.Cursor | None, month: Month, dir: Dir, rx: Bytes, tx: Bytes) -> None:
        if cur is not None:
            self._month_put(cur, month, dir, rx, tx)
            return
        with self._kernel.tx(owner=OWNER) as own:
            self._month_put(own, month, dir, rx, tx)

    @staticmethod
    def _month_put(cur: sqlite3.Cursor, month: Month, dir: Dir, rx: Bytes, tx: Bytes) -> None:
        cur.execute("DELETE FROM reserve_traffic_monthly WHERE month = ? AND dir = ?", (str(month), str(dir)))
        cur.execute(f"INSERT INTO reserve_traffic_monthly (month, dir, rx, tx, archived_at) VALUES (?, ?, ?, ?, {NOW})",
                    (str(month), str(dir), int(rx), int(tx)))

    def months(self, limit: int = 12) -> tuple[MonthRow, ...]:
        rows = self._kernel.conn().execute(
            "SELECT month, dir, rx, tx, archived_at FROM reserve_traffic_monthly ORDER BY month DESC, dir LIMIT ?",
            (max(0, int(limit)),)).fetchall()
        return tuple(_month(r) for r in rows)

    def month(self, month: Month, dir: Dir) -> MonthRow | None:
        row = self._kernel.conn().execute(
            "SELECT month, dir, rx, tx, archived_at FROM reserve_traffic_monthly WHERE month = ? AND dir = ?",
            (str(month), str(dir))).fetchone()
        return None if row is None else _month(row)


__all__ = ["NOW", "OWNER", "Store"]
