"""
plan.py — план восстановления: линия базы, сопоставление шлюзов копии с
текущими, числа для вопроса.

Одна функция на бота и терминал: бот показывает план в вопросе, а
tools/restore_merge.py по тому же плану сливает копию с текущим. Читает обе
базы только на чтение и файлы линков на диске; ничего не пишет. Здесь же —
кто администратор в базе копии (`copy_admins`): сверка «своя ли копия» из чата.

Линия базы (db_line): та же — тот же сервер или его продолжение; другая —
чистый сервер (профилей нет, кроме служебного и админа), текущая база не
читается или копия чужого сервера на сервер со своими данными. Ключ
сопоставления шлюзов — номер слота; внутри слота ключи говорят, что
изменилось.

Место плана (`Site`) — пути установки, ключи линков на диске, число
администратора, профили сверх него и «сейчас» — отдаёт вызывающий; прежний
путь модуля ставит своё место при импорте (`SITE`), и вызовы без места идут по
нему.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from datetime import datetime
from typing import Any, Protocol

from awgbot.agent.backups._plantypes import (C_ADDED, C_DEVICE, C_REKEYED, C_REMOVED, C_RESTORED, C_SAME,
                                             C_TWIN, CLEAN, FOREIGN, REMOVED_KEY, SAME, UNREADABLE, Plan,
                                             SlotPlan, _known)
from awgbot.agent.kernel import state as _kstate
from awgbot.agent.kernel.clock import STORE_TZ

__all__ = ["SAME", "CLEAN", "UNREADABLE", "FOREIGN", "C_SAME", "C_REKEYED", "C_DEVICE", "C_TWIN", "C_REMOVED",
           "C_RESTORED", "C_ADDED", "REMOVED_KEY", "Plan", "SlotPlan", "Site", "SITE", "_known", "removed_journal",
           "plan", "plan_for_dir", "conf_value", "conf_host", "copy_admins"]


class Site(Protocol):
    """Где план берёт то, что знает только установка (читается при каждом вызове)."""

    def awg_dir(self) -> str: ...

    def root_dir(self) -> str: ...

    def conf_dir(self) -> str: ...

    def db_path(self) -> str: ...

    def now(self) -> datetime: ...

    def link_pubs(self, link_if: str, *, awg_dir: str, root_dir: str) -> tuple[str, str]:
        """(ключ шлюзовой стороны линка, ключ стороны ВПС) по файлам на диске."""

    def profiles_besides_admin(self, con: sqlite3.Connection) -> int:
        """Профили базы `con` (кроме служебного), не привязанные к администратору."""


SITE: Site | None = None               # место прежнего пути — ставится при его импорте


def _site(site: Site | None) -> Site:
    got = site or SITE
    if got is None:
        raise RuntimeError("плану восстановления не отдано место установки")
    return got


def _moment(s: Any) -> datetime:
    """Момент из базы или метки (любое смещение; наивный — пояс хранения)."""
    value = datetime.fromisoformat(s)
    return value if value.tzinfo is not None else value.replace(tzinfo=STORE_TZ)


def _ro(path: str) -> sqlite3.Connection:
    if not os.path.exists(path):
        raise sqlite3.OperationalError("нет файла базы")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    _kstate.probe(con)                                             # не база или чужая схема — DatabaseError
    return con


def _state(con: sqlite3.Connection, key: str) -> str:
    value = _kstate.get(con, key)
    return str(value) if value is not None else ""


def removed_journal(con: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        data = json.loads(_state(con, REMOVED_KEY) or "[]")
    except ValueError:
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _slots(con: sqlite3.Connection, awg_dir: str, root_dir: str, site: Site) -> dict[int, dict[str, Any]]:
    """Слоты базы: {номер: {link_if, label, name, device_pub, twin_pub,
    link_gw_pub, link_vps_pub}} — ключи линка по файлам на диске."""
    out = {}
    for g in con.execute("SELECT id, device_id, link_if, label FROM gateways ORDER BY id"):
        dev = con.execute("SELECT id, name, public_key, twin_of FROM devices WHERE id = ?",
                          (g["device_id"],)).fetchone()
        twin = None
        if dev is not None:
            twin = con.execute("SELECT public_key FROM devices WHERE twin_of = ? OR id = ?",
                               (dev["id"], dev["twin_of"] or -1)).fetchone()
        gw_pub, vps_pub = site.link_pubs(g["link_if"], awg_dir=awg_dir, root_dir=root_dir)
        out[int(g["id"])] = {"link_if": g["link_if"], "label": g["label"] or "",
                             "name": dev["name"] if dev is not None else "",
                             "device_pub": dev["public_key"] if dev is not None else "",
                             "twin_pub": twin["public_key"] if twin is not None else "",
                             "link_gw_pub": gw_pub, "link_vps_pub": vps_pub}
    return out


def _expired_now(con: sqlite3.Connection, now: datetime) -> int:
    n = 0
    for r in con.execute("SELECT s.period_end FROM clients c JOIN client_subscription s ON s.client_id = c.id "
                         "WHERE c.is_service = 0 AND c.activation_status = 'active' "
                         "AND s.status = 'active' AND s.period_end IS NOT NULL"):
        try:
            if int(_moment(r[0]).timestamp() - now.timestamp()) <= 0:
                n += 1
        except (ValueError, TypeError):
            continue
    return n


def _case(copy: dict[str, Any], cur: dict[str, Any], *, by_files: bool) -> str:
    if not by_files and copy.get("device_pub") != cur.get("device_pub"):
        return C_DEVICE
    if (copy.get("link_gw_pub"), copy.get("link_vps_pub")) != (cur.get("link_gw_pub"), cur.get("link_vps_pub")):
        return C_REKEYED
    if not by_files and copy.get("twin_pub", "") != cur.get("twin_pub", ""):
        return C_TWIN
    return C_SAME


def _slot_plan(n: int, src: dict[str, Any], case: str) -> SlotPlan:
    return SlotPlan(slot=n, case=case, name=str(src.get("name") or ""), label=str(src.get("label") or ""),
                    link_if=str(src.get("link_if") or ""))


def _readded(journal: list[dict[str, Any]], copy_gws: dict[int, Any], created_at: str) -> set[int]:
    """Слоты бэкапа, снятые после него (журнал: снят позже даты бэкапа)."""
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
        if n in copy_gws and when.timestamp() - made.timestamp() >= 0:   # слот в бэкапе есть — снят не раньше
            out.add(n)
    return out


def plan(meta: dict[str, Any], copy_db: str, cur_db: str, *, awg_dir: str | None = None,
         root_dir: str | None = None, host_copy: str = "", host_cur: str = "", now: datetime | None = None,
         site: Site | None = None) -> Plan:
    """План по метке и базе копии и по текущей базе."""
    where = _site(site)
    awg_dir = awg_dir or where.awg_dir()
    root_dir = root_dir or where.root_dir()
    now = now or where.now()
    copy_gws = {int(g["slot"]): g for g in meta.get("gateways") or [] if isinstance(g, dict) and g.get("slot")}
    p = Plan(line=FOREIGN, created_at=str(meta.get("created_at") or ""),
             host_copy=host_copy, host_cur=host_cur)    # «отличается» — сравнением при показе
    cur: sqlite3.Connection | None
    try:
        cur = _ro(cur_db)
    except sqlite3.Error:
        cur = None
    # closing: «with» соединения sqlite3 — транзакция, а не закрытие; файл копии держался бы до сборщика
    with contextlib.closing(sqlite3.connect(f"file:{copy_db}?mode=ro", uri=True)) as cp:
        copy_line = str(meta.get("db_line") or "") or _state(cp, "db_line")
        if cur is None:
            p.line = UNREADABLE
        else:
            cur_line = _state(cur, "db_line")
            if cur_line and cur_line == copy_line:
                p.line = SAME
            elif where.profiles_besides_admin(cur) == 0:
                p.line = CLEAN
            else:
                p.line = FOREIGN
        if p.line != SAME:
            p.expired_now = _expired_now(cp, now)
    try:
        if cur is None:
            # базы нет — слоты по файлам линков на диске: на них живут шлюзы
            cur_slots = {}
            for n, g in copy_gws.items():
                gw_pub, vps_pub = where.link_pubs(g.get("link_if", ""), awg_dir=awg_dir, root_dir=root_dir)
                if gw_pub and vps_pub:
                    cur_slots[n] = {**g, "link_gw_pub": gw_pub, "link_vps_pub": vps_pub}
            journal: list[dict[str, Any]] = []
        else:
            cur_slots = _slots(cur, awg_dir, root_dir, where)
            journal = removed_journal(cur)
        # пустой сервер — только на другой линии: на той же журнал снятых
        # чистится по сроку, и «слотов нет» значит «все сняли», а не «новый»
        p.empty = p.line != SAME and cur is not None and not cur_slots and not journal
        if p.line == FOREIGN and cur is not None:
            slot_devs = set()
            for n in cur_slots:
                row = cur.execute("SELECT device_id FROM gateways WHERE id = ?", (n,)).fetchone()
                if row is not None:
                    slot_devs.add(int(row[0]))
                    slot_devs.update(int(r[0]) for r in cur.execute(
                        "SELECT id FROM devices WHERE twin_of = ?", (int(row[0]),)))
            devs = sum(1 for r in cur.execute("SELECT d.id FROM devices d JOIN clients c ON c.id = d.client_id "
                                              "WHERE c.is_service = 0") if int(r[0]) not in slot_devs)
            p.replaced = (where.profiles_besides_admin(cur), devs)
    finally:
        if cur is not None:
            cur.close()
    readded = _readded(journal, copy_gws, p.created_at)
    for n in sorted(set(copy_gws) | set(cur_slots)):
        copy, now_ = copy_gws.get(n), cur_slots.get(n)
        if copy and now_ and n in readded:
            # снят после бэкапа и назначен заново: в бэкапе — снятый, сейчас —
            # добавленный; настройки снятого новому не предлагаются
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
    """Привязки Telegram администратора (участника с ролью `admin`) в базе копии —
    базе в памяти из её байтов, файл не пишется. Участников в базе нет (копия
    4.x) или база не читается — `None`: сверять администратора не по чему."""
    data = bytearray(raw)
    if data[18:20] == b"\x02\x02":
        data[18:20] = b"\x01\x01"      # снимок базы в режиме WAL: база в памяти журнала WAL не держит
    with contextlib.closing(sqlite3.connect(":memory:")) as con:
        try:
            con.deserialize(bytes(data))
            rows = con.execute("SELECT i.subject FROM participant_roles r "
                               "JOIN identities i ON i.participant_id = r.participant_id "
                               "WHERE r.role = 'admin' AND i.provider = 'telegram' ORDER BY i.id").fetchall()
        except sqlite3.Error:
            return None
    return tuple(str(r[0]) for r in rows)


def plan_for_dir(meta: dict[str, Any], copy_dir: str, *, cur_db: str | None = None, conf_dir: str | None = None,
                 awg_dir: str | None = None, root_dir: str | None = None, now: datetime | None = None,
                 site: Site | None = None) -> Plan:
    """План по распакованной копии (state/…) и текущему хосту: адреса сервера —
    из app.yaml копии и текущего."""
    where = _site(site)
    cur_host = conf_host(os.path.join(conf_dir or where.conf_dir(), "app.yaml"))
    return plan(meta, os.path.join(copy_dir, "state", "bot.db"), cur_db or where.db_path(),
                awg_dir=awg_dir, root_dir=root_dir,
                host_copy=conf_host(os.path.join(copy_dir, "state", "conf", "app.yaml")) or cur_host,
                host_cur=cur_host, now=now, site=where)


def conf_value(path: str, keys: tuple[str, ...]) -> str:
    """Значение из app.yaml по пути ключей; нет — пусто."""
    import yaml  # type: ignore[import-untyped]  # заглушек типов PyYAML в окружении нет
    try:
        with open(path, encoding="utf-8") as f:
            doc = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):
        return ""
    for k in keys:
        if not isinstance(doc, dict):
            return ""
        doc = doc.get(k)
    return "" if doc is None or isinstance(doc, dict) else str(doc)


def conf_host(path: str) -> str:
    """network.server_host из app.yaml."""
    return conf_value(path, ("network", "server_host"))
