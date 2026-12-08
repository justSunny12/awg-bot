"""plan.py — план восстановления: линия базы, сопоставление шлюзов копии с текущими, числа для вопроса.

Один план на бота и на слияние после остановки службы: бот показывает его в вопросе, слияние исполняет
тот же (сверяет `signature`). Читает обе базы только на чтение и ничего не пишет.

Линия базы: та же — тот же сервер или его продолжение; другая — чистый сервер (профилей нет, кроме
служебного и администратора), текущая база не читается или копия чужого сервера на сервер со своими
данными. Ключ сопоставления шлюзов — номер слота; внутри слота ключи говорят, что изменилось: ключи
линка (копии — из её описи, текущие — отпечатком нынешней пары из чтения слотов; не прочитан — «не узнать», а не
«сменились»), устройство, двойник переезда. Слот снят после копии и назначен заново — в копии он снятый, сейчас — добавленный.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Final, Iterable, Mapping

from awgbot.agent.backups._plantypes import (C_ADDED, C_DEVICE, C_REKEYED, C_REMOVED, C_RESTORED, C_SAME, C_TWIN,
                                             C_UNREAD, CLEAN, FOREIGN, SAME, UNREADABLE, Plan, SlotPlan)
from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.errors import DbFileError
from awgbot.agent.kernel.wholedb import Ro, open_ro
from awgbot.agent.wire.gwchan.prints import key_fp

DB_LINE: Final = "db_line"                 # линия базы (ключ ядра): та же — тот же сервер или его продолжение
REMOVED: Final = "gw_removed"              # журнал снятых слотов (ключ слотов): слот снят после копии

LinkPrints = Mapping[str, str]                 # линк → отпечаток нынешней пары ключей (`Link.keys_print`); пусто — не прочитан
ADMIN_ROLE = "admin"


def _moment(s: Any) -> datetime:
    value = datetime.fromisoformat(str(s))
    return value if value.tzinfo is not None else value.replace(tzinfo=STORE_TZ)


def removed_journal(con: Ro) -> list[dict[str, Any]]:
    try:
        data = json.loads(con.state(REMOVED) or "[]")
    except ValueError:
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def profiles_besides_admin(con: Ro) -> int:
    """Профили базы (кроме служебного), не привязанные к участнику с ролью администратора."""
    row = con.one(("clients", "participant_roles"), "SELECT COUNT(*) FROM clients WHERE is_service = 0 AND (participant_id IS NULL OR "
               "participant_id NOT IN (SELECT participant_id FROM participant_roles WHERE role = ?))", (ADMIN_ROLE,))
    return int(row[0]) if row is not None else 0


def _slots(con: Ro, prints: LinkPrints) -> dict[int, dict[str, Any]]:
    """Слоты базы: {номер: {link_if, label, name, device_pub, twin_pub, link_print}}."""
    out = {}
    for g in con.rows(("gateways",), "SELECT id, device_id, link_if, label FROM gateways ORDER BY id"):
        dev = con.one(("devices",), "SELECT id, name, public_key, twin_of FROM devices WHERE id = ?", (g["device_id"],))
        twin = None
        if dev is not None:
            twin = con.one(("devices",), "SELECT public_key FROM devices WHERE twin_of = ? OR id = ?",
                        (dev["id"], dev["twin_of"] or -1))
        out[int(g["id"])] = {"link_if": g["link_if"], "label": g["label"] or "",
                             "name": dev["name"] if dev is not None else "",
                             "device_pub": dev["public_key"] if dev is not None else "",
                             "twin_pub": twin["public_key"] if twin is not None else "",
                             "link_print": prints.get(str(g["link_if"]), "")}
    return out


def _expired_now(con: Ro, now: datetime) -> int:
    n = 0
    for r in con.rows(("clients", "client_subscription"), "SELECT s.period_end FROM clients c JOIN client_subscription s ON s.client_id = c.id "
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
    # ключи копии — из её описи открытыми, текущие — отпечатком пары: сверка — отпечатком той же формы
    was = key_fp(str(copy.get("link_gw_pub") or ""), str(copy.get("link_vps_pub") or ""))
    now = str(cur.get("link_print") or "")
    if now and was != now:
        return C_REKEYED
    if not by_files and copy.get("twin_pub", "") != cur.get("twin_pub", ""):
        return C_TWIN
    return C_SAME if now else C_UNREAD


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


def _admin_devices(cur: Ro, slots: Mapping[int, Any]) -> int:
    """Устройства базы (кроме служебного профиля и устройств слотов) — сколько пропадёт с чужой копией."""
    slot_devs: set[int] = set()
    for n in slots:
        row = cur.one(("gateways",), "SELECT device_id FROM gateways WHERE id = ?", (n,))
        if row is not None:
            slot_devs.add(int(row[0]))
            slot_devs.update(int(r[0]) for r in cur.rows(("devices",), "SELECT id FROM devices WHERE twin_of = ?", (int(row[0]),)))
    return sum(1 for r in cur.rows(("devices", "clients"), "SELECT d.id FROM devices d JOIN clients c ON c.id = d.client_id "
                                  "WHERE c.is_service = 0") if int(r[0]) not in slot_devs)


def slot_devices(con: Ro, slots: Iterable[int]) -> frozenset[int]:
    """Записи устройств базы на местах слотов `slots`: устройство слота и его двойники переезда (в обе стороны)."""
    out: set[int] = set()
    for n in slots:
        row = con.one(("gateways", "devices"), "SELECT g.device_id, d.twin_of FROM gateways g "
                      "LEFT JOIN devices d ON d.id = g.device_id WHERE g.id = ?", (n,))
        if row is None or row[0] is None:
            continue
        dev = int(row[0])
        out.add(dev)
        if row[1] is not None:
            out.add(int(row[1]))
        out.update(int(r[0]) for r in con.rows(("devices",), "SELECT id FROM devices WHERE twin_of = ?", (dev,)))
    return frozenset(out)


def plan(meta: Mapping[str, Any], copy_db: str, cur_db: str | None, *, prints: LinkPrints, now: datetime,
         host_copy: str = "", host_cur: str = "") -> Plan:
    """План по метке и базе копии и по текущей базе (`None` или не читается — по файлам линков: на них
    живут шлюзы). `prints` — отпечатки пар ключей текущих линков чтением слотов."""
    copy_gws = {int(g["slot"]): g for g in meta.get("gateways") or [] if isinstance(g, dict) and g.get("slot")}
    p = Plan(line=FOREIGN, created_at=str(meta.get("created_at") or ""), host_copy=host_copy, host_cur=host_cur,
             version=str(meta.get("version") or ""))
    cur: Ro | None
    try:
        cur = open_ro(cur_db) if cur_db else None
    except DbFileError:
        cur = None
    # база копии — без проверки таблиц состояния: линию даёт метка, ключ базы — запасной путь
    with open_ro(copy_db, probe=False) as cp:
        copy_line = str(meta.get("db_line") or "") or cp.state(DB_LINE)
        if cur is None:
            p.line = UNREADABLE
        else:
            cur_line = cur.state(DB_LINE)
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
                link = str(g.get("link_if") or "")
                if link in prints:                     # линк назван слотами; пустой отпечаток — «не прочитан»
                    cur_slots[n] = {**g, "link_print": prints[link]}
            journal: list[dict[str, Any]] = []
        else:
            cur_slots = _slots(cur, prints)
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


__all__ = ["CLEAN", "FOREIGN", "LinkPrints", "SAME", "UNREADABLE", "plan", "profiles_besides_admin", "removed_journal",
           "slot_devices"]
