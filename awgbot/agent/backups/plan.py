"""plan.py — план восстановления: линия базы, сопоставление шлюзов копии с текущими, числа для вопроса.

Один план на бота и на слияние после остановки службы: бот показывает его в вопросе, слияние исполняет
тот же (сверяет `signature`). Читает обе базы только на чтение и ничего не пишет. Здесь же — кто
администратор в базе копии (`copy_admins`): сверка «своя ли копия» из чата.

Линия базы: та же — тот же сервер или его продолжение; другая — чистый сервер (профилей нет, кроме
служебного и администратора), текущая база не читается или копия чужого сервера на сервер со своими
данными. Ключ сопоставления шлюзов — номер слота; внутри слота ключи говорят, что изменилось: ключи
линка (копии — из её описи, текущие — из конфигов, которые отдала служба хоста), устройство, двойник
переезда. Слот снят после копии и назначен заново — в копии он снятый, сейчас — добавленный.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from datetime import datetime
from typing import Any, Mapping

from awgbot.agent.backups import _wholedb
from awgbot.agent.backups._plantypes import (C_ADDED, C_DEVICE, C_REKEYED, C_REMOVED, C_RESTORED, C_SAME, C_TWIN,
                                             CLEAN, FOREIGN, SAME, UNREADABLE, Plan, SlotPlan)
from awgbot.agent.kernel.clock import STORE_TZ

LinkPubs = Mapping[str, tuple[str, str]]       # линк → (ключ шлюзовой стороны, ключ стороны сервера)
ADMIN_ROLE = "admin"


def _moment(s: Any) -> datetime:
    value = datetime.fromisoformat(str(s))
    return value if value.tzinfo is not None else value.replace(tzinfo=STORE_TZ)


def _ro(path: str) -> sqlite3.Connection:
    if not os.path.exists(path):
        raise sqlite3.OperationalError("нет файла базы")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    _wholedb.probe(con)                                     # не база или чужая схема — DatabaseError
    return con


def _q(con: sqlite3.Connection, sql: str, args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    """Строки запроса; таблицы нет (модуля нет в сборке этой базы) — пусто."""
    try:
        return list(con.execute(sql, args).fetchall())
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            return []
        raise


def _one(con: sqlite3.Connection, sql: str, args: tuple[Any, ...] = ()) -> sqlite3.Row | None:
    got = _q(con, sql, args)
    return got[0] if got else None


def _state(con: sqlite3.Connection, key: str) -> str:
    try:
        return _wholedb.get(con, key) or ""
    except sqlite3.Error:
        return ""


def removed_journal(con: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        data = json.loads(_state(con, _wholedb.REMOVED) or "[]")
    except ValueError:
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def profiles_besides_admin(con: sqlite3.Connection) -> int:
    """Профили базы (кроме служебного), не привязанные к участнику с ролью администратора."""
    row = _one(con, "SELECT COUNT(*) FROM clients WHERE is_service = 0 AND (participant_id IS NULL OR "
               "participant_id NOT IN (SELECT participant_id FROM participant_roles WHERE role = ?))", (ADMIN_ROLE,))
    return int(row[0]) if row is not None else 0


def _slots(con: sqlite3.Connection, pubs: LinkPubs) -> dict[int, dict[str, Any]]:
    """Слоты базы: {номер: {link_if, label, name, device_pub, twin_pub, link_gw_pub, link_vps_pub}}."""
    out = {}
    for g in _q(con, "SELECT id, device_id, link_if, label FROM gateways ORDER BY id"):
        dev = _one(con, "SELECT id, name, public_key, twin_of FROM devices WHERE id = ?", (g["device_id"],))
        twin = None
        if dev is not None:
            twin = _one(con, "SELECT public_key FROM devices WHERE twin_of = ? OR id = ?",
                        (dev["id"], dev["twin_of"] or -1))
        gw_pub, vps_pub = pubs.get(str(g["link_if"]), ("", ""))
        out[int(g["id"])] = {"link_if": g["link_if"], "label": g["label"] or "",
                             "name": dev["name"] if dev is not None else "",
                             "device_pub": dev["public_key"] if dev is not None else "",
                             "twin_pub": twin["public_key"] if twin is not None else "",
                             "link_gw_pub": gw_pub, "link_vps_pub": vps_pub}
    return out


def _expired_now(con: sqlite3.Connection, now: datetime) -> int:
    n = 0
    for r in _q(con, "SELECT s.period_end FROM clients c JOIN client_subscription s ON s.client_id = c.id "
                     "WHERE c.is_service = 0 AND c.activation_status = 'active' "
                     "AND s.status = 'active' AND s.period_end IS NOT NULL"):
        try:
            if int(_moment(r[0]).timestamp() - now.timestamp()) <= 0:
                n += 1
        except (ValueError, TypeError):
            continue
    return n


def _case(copy: Mapping[str, Any], cur: Mapping[str, Any], *, by_files: bool) -> str:
    if not by_files and copy.get("device_pub") != cur.get("device_pub"):
        return C_DEVICE
    if (copy.get("link_gw_pub"), copy.get("link_vps_pub")) != (cur.get("link_gw_pub"), cur.get("link_vps_pub")):
        return C_REKEYED
    if not by_files and copy.get("twin_pub", "") != cur.get("twin_pub", ""):
        return C_TWIN
    return C_SAME


def _slot_plan(n: int, src: Mapping[str, Any], case: str) -> SlotPlan:
    return SlotPlan(slot=n, case=case, name=str(src.get("name") or ""), label=str(src.get("label") or ""),
                    link_if=str(src.get("link_if") or ""))


def _readded(journal: list[dict[str, Any]], copy_gws: Mapping[int, Any], created_at: str) -> set[int]:
    """Слоты копии, снятые после неё (журнал: снят не раньше момента копии)."""
    out: set[int] = set()
    try:
        made = _moment(created_at)
    except (ValueError, TypeError):
        return out
    for r in journal:
        try:
            n = int(r.get("slot") or 0)
            when = _moment(str(r.get("at") or ""))
        except (ValueError, TypeError):
            continue
        if n in copy_gws and when.timestamp() - made.timestamp() >= 0:
            out.add(n)
    return out


def _admin_devices(cur: sqlite3.Connection, slots: Mapping[int, Any]) -> int:
    """Устройства базы (кроме служебного профиля и устройств слотов) — сколько пропадёт с чужой копией."""
    slot_devs: set[int] = set()
    for n in slots:
        row = _one(cur, "SELECT device_id FROM gateways WHERE id = ?", (n,))
        if row is not None:
            slot_devs.add(int(row[0]))
            slot_devs.update(int(r[0]) for r in _q(cur, "SELECT id FROM devices WHERE twin_of = ?", (int(row[0]),)))
    return sum(1 for r in _q(cur, "SELECT d.id FROM devices d JOIN clients c ON c.id = d.client_id "
                                  "WHERE c.is_service = 0") if int(r[0]) not in slot_devs)


def plan(meta: Mapping[str, Any], copy_db: str, cur_db: str | None, *, pubs: LinkPubs, now: datetime,
         host_copy: str = "", host_cur: str = "") -> Plan:
    """План по метке и базе копии и по текущей базе (`None` или не читается — по файлам линков: на них
    живут шлюзы). `pubs` — ключи текущих линков по конфигам хоста."""
    copy_gws = {int(g["slot"]): g for g in meta.get("gateways") or [] if isinstance(g, dict) and g.get("slot")}
    p = Plan(line=FOREIGN, created_at=str(meta.get("created_at") or ""), host_copy=host_copy, host_cur=host_cur,
             version=str(meta.get("version") or ""))
    cur: sqlite3.Connection | None
    try:
        cur = _ro(cur_db) if cur_db else None
    except sqlite3.Error:
        cur = None
    # closing: «with» соединения sqlite3 — транзакция, а не закрытие; файл копии держался бы до сборщика
    with contextlib.closing(sqlite3.connect(f"file:{copy_db}?mode=ro", uri=True)) as cp:
        copy_line = str(meta.get("db_line") or "") or _state(cp, _wholedb.DB_LINE)
        if cur is None:
            p.line = UNREADABLE
        else:
            cur_line = _state(cur, _wholedb.DB_LINE)
            if cur_line and cur_line == copy_line:
                p.line = SAME
            elif profiles_besides_admin(cur) == 0:
                p.line = CLEAN
            else:
                p.line = FOREIGN
        if p.line != SAME:
            p.expired_now = _expired_now(cp, now)
    try:
        if cur is None:
            cur_slots: dict[int, dict[str, Any]] = {}
            for n, g in copy_gws.items():
                gw_pub, vps_pub = pubs.get(str(g.get("link_if") or ""), ("", ""))
                if gw_pub and vps_pub:
                    cur_slots[n] = {**g, "link_gw_pub": gw_pub, "link_vps_pub": vps_pub}
            journal: list[dict[str, Any]] = []
        else:
            cur_slots = _slots(cur, pubs)
            journal = removed_journal(cur)
        # пустой сервер — только на другой линии: на той же журнал снятых чистится по сроку, и «слотов нет»
        # значит «все сняли», а не «новый»
        p.empty = p.line != SAME and cur is not None and not cur_slots and not journal
        if p.line == FOREIGN and cur is not None:
            p.replaced = (profiles_besides_admin(cur), _admin_devices(cur, cur_slots))
    finally:
        if cur is not None:
            cur.close()
    readded = _readded(journal, copy_gws, p.created_at)
    for n in sorted(set(copy_gws) | set(cur_slots)):
        copy, now_ = copy_gws.get(n), cur_slots.get(n)
        if copy and now_ and n in readded:
            p.slots.append(_slot_plan(n, copy, C_REMOVED))
            p.slots.append(_slot_plan(n, now_, C_ADDED))
            continue
        src = now_ or copy or {}
        sp = _slot_plan(n, src, "")
        if copy and now_:
            sp.case = _case(copy, now_, by_files=cur is None)
        elif copy:
            sp.case = C_RESTORED if p.empty else C_REMOVED
        else:
            sp.case = C_ADDED
        p.slots.append(sp)
    p.first_slot_back = cur is None and 1 in cur_slots
    return p


def copy_admins(raw: bytes) -> tuple[str, ...] | None:
    """Привязки Telegram администратора (участника с ролью `admin`) в базе копии — базе в памяти из её
    байтов, файл не пишется. База не читается — `None`: сверять не по чему."""
    data = bytearray(raw)
    if data[18:20] == b"\x02\x02":
        data[18:20] = b"\x01\x01"                     # снимок в режиме WAL: база в памяти журнала WAL не держит
    with contextlib.closing(sqlite3.connect(":memory:")) as con:
        try:
            con.deserialize(bytes(data))
            rows = con.execute("SELECT i.subject FROM participant_roles r "
                               "JOIN identities i ON i.participant_id = r.participant_id "
                               "WHERE r.role = ? AND i.provider = 'telegram' ORDER BY i.id", (ADMIN_ROLE,)).fetchall()
        except sqlite3.Error:
            return None
    return tuple(str(r[0]) for r in rows)


__all__ = ["CLEAN", "FOREIGN", "LinkPubs", "SAME", "UNREADABLE", "copy_admins", "plan", "profiles_besides_admin",
           "removed_journal"]
