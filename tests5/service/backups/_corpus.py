"""Сторона текущего кода у корпуса «до и после» восстановления: описание сценария (`restore420.scenarios`) — в
базы схемы сервера, слияние теми же шагами, что вход (ключи по реестру, шаги владельцев в порядке слоёв,
пересчёт подписок и учёта, закрытые адреса — одной транзакцией), проекция результата в форме эталона.

План сценария — из описания (линия и случаи слотов эталона): план тега с ним совпал, а сверку плана с
базами проверяют тесты плана и входа. Администратор стороны — участник с ролью `admin`, привязкой
Telegram того же номера и `cli:root`; приглашение — код назначения `profile` (в базе — хэш).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from awgbot.agent import restore as entry
from awgbot.agent import roles
from awgbot.agent.backups import merging as bk, plan as _plan
from awgbot.agent.backups._plantypes import Plan, SlotPlan
from awgbot.agent.kernel import merging
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.merging import Merging
from awgbot.agent.kernel.wholedb import Ro, copy_file, open_ro
from awgbot.agent.main import Settings
from awgbot.proto import owners
from tests5.fixtures.restore420 import scenarios as S
from tests5.kit.clock import FakeClock
from tests5.kit.db import kernel_db

REG = owners.load()
STATE_TABLES = tuple(r.name for r in REG.of_kind("state"))
SERVICE_AT = "2026-01-01T00:00:00+03:00"
NOW = datetime.fromisoformat(S.NOW)
P_FIELDS = ("id", "name", "tg", "device_limit", "kind", "block", "active", "invite", "sub", "quota")
D_FIELDS = ("id", "name", "owner", "holder", "address", "iface", "twin", "block", "traffic")
PEOPLE = ("admin", "blocked", "lost")


def sha(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _state_table(key: str) -> str | None:
    found = [t for t in STATE_TABLES if REG.find_state(key, table=t) is not None]
    return found[0] if len(found) == 1 else None


def _gateways(side: S.Side) -> set[str]:
    """Ключи записей в слотах с их парами: у таких записей признак слота стоит (его ставит модуль слотов и
    на второй записи пары)."""
    slot = {s.device for s in side.slots}
    out = set(slot)
    for d in side.devices:
        if d.twin in slot:
            out.add(d.pub)
        if d.pub in slot and d.twin:
            out.add(d.twin)
    return out


def fill(kernel: Kernel, side: S.Side) -> None:
    con = kernel.conn()
    with kernel.tx(immediate=True):
        con.execute("INSERT INTO clients (id, participant_id, name, device_limit, activation_status, is_service, "
                    "created_at, kind) VALUES (1, NULL, '', 0, 'active', 1, ?, 'owner')", (SERVICE_AT,))
        for p in side.profiles:
            pid = None
            if p.tg is not None:
                pid = con.execute("INSERT INTO participants (name, created_at) VALUES ('', ?)",
                                  (p.created_at,)).lastrowid
                con.execute("INSERT INTO identities (participant_id, provider, subject, created_at) "
                            "VALUES (?, 'telegram', ?, ?)", (pid, str(p.tg), p.created_at))
                if p.tg == side.admin:
                    con.execute("INSERT INTO participant_roles (participant_id, role) VALUES (?, 'admin')", (pid,))
                    con.execute("INSERT INTO identities (participant_id, provider, subject, created_at) "
                                "VALUES (?, 'cli', 'root', ?)", (pid, p.created_at))
            con.execute("INSERT INTO clients (id, participant_id, name, device_limit, activation_status, is_service, "
                        "created_at, kind) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                        (p.id, pid if p.active else None, p.name, p.device_limit,
                         "active" if p.active else "pending", p.created_at, p.kind))
            if p.invite:
                con.execute("INSERT INTO claims (code_sha256, purpose, target_id, created_by, created_at) "
                            "VALUES (?, 'profile', ?, 'telegram:1', ?)", (sha(p.invite), p.id, p.created_at))
            con.execute("INSERT INTO client_subscription (client_id, period_start, period_end, period_kind, status, "
                        "notified_thresholds) VALUES (?, ?, ?, ?, ?, ?)",
                        (p.id, p.sub.start, p.sub.end, p.sub.kind, p.sub.status, p.sub.notified))
            con.execute("INSERT INTO client_quota (client_id, traffic_limit, bonus_bytes, traffic_notified) "
                        "VALUES (?, ?, ?, ?)", (p.id, p.traffic_limit, p.bonus, p.traffic_notified))
            if p.block:
                con.execute("INSERT INTO block_profile (profile_id, reasons) VALUES (?, ?)", (p.id, p.block))
        ids = {d.pub: d.id for d in side.devices}
        gw = _gateways(side)
        for d in side.devices:
            con.execute("INSERT INTO devices (id, client_id, name, private_key, public_key, preshared_key, address, "
                        "iface, is_gateway, twin_of, created_at, holder_client_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (d.id, d.profile, d.name, S.key(d.id + 100), d.pub, S.key(d.id + 150), d.address, d.iface,
                         int(d.pub in gw), ids[d.twin] if d.twin else None, d.created_at, d.holder))
            con.execute("INSERT INTO device_traffic (device_id, traffic_limit, traffic_rx_month, traffic_tx_month) "
                        "VALUES (?, ?, ?, ?)", (d.id, d.limit, d.rx, d.tx))
            if d.block:
                con.execute("INSERT INTO block_device (device_id, reasons) VALUES (?, ?)", (d.id, d.block))
        for s in side.slots:
            con.execute("INSERT INTO gateways (id, device_id, link_if, link_port, link_cidr, label, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (s.n, ids[s.device], s.link_if, s.port, s.cidr, s.label,
                                                         s.created_at))
        state = dict(side.state)
        state["db_line"] = side.line
        if side.phrase:
            state["backup_passphrase"] = side.phrase
        if side.removed:
            state["gw_removed"] = json.dumps([{"slot": n, "at": at} for n, at in side.removed])
        for k, v in state.items():
            table = _state_table(k)
            if table is not None:
                con.execute(f"INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) "
                            "DO UPDATE SET value = excluded.value", (k, v, SERVICE_AT))


def side_db(path: Path, side: S.Side) -> Path:
    if side.unreadable:
        path.write_bytes(b"not a database at all")
        return path
    kernel = kernel_db(path, roles.defs("server"))
    try:
        fill(kernel, side)
        kernel.conn().execute("PRAGMA journal_mode = DELETE")
    finally:
        kernel.close()
    return path


@dataclass
class Merged:
    result: Path
    copy: Path
    m: Merging
    blocked: list[str]


def settings(tmp: Path) -> Settings:
    for d in ("data", "etc/agent"):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    return Settings(role="server", sock=str(tmp / "a.sock"), core_sock=str(tmp / "absent.sock"), data=tmp / "data",
                    etc=tmp / "etc", bot_uid=None, sock_gid=None)


@contextlib.contextmanager
def _ro(path: Path | None) -> Iterator[Ro | None]:
    if path is None:
        yield None
        return
    with open_ro(path) as db:
        yield db


def merge(tmp: Path, sc: S.Scenario, *, copy: S.Side | None = None, live: S.Side | None = None,
          before: Callable[[Path, Path], None] | None = None) -> Merged:
    """Слияние сценария шагами входа; `copy`, `live` — замена сторон описания, `before(копия, живая)` —
    правка баз до слияния (тесты шагов)."""
    tmp.mkdir(parents=True, exist_ok=True)
    copy_path = side_db(tmp / "copy.db", copy or sc.copy)
    live_side = live or sc.live
    live_path = side_db(tmp / "live.db", live_side)
    if before is not None:
        before(copy_path, live_path)
    same = sc.line == "same"
    result = tmp / "result.db"
    copy_file(live_path if same else copy_path, result)
    clock = FakeClock(NOW)
    kernel = Kernel(result)
    try:
        assembled = entry.assemble(settings(tmp), kernel, clock.clock)
        second = copy_path if same else None if live_side.unreadable else live_path
        with open_ro(copy_path) as copy_ro, _ro(second) as other:
            fates = bk.fates(Plan(sc.line, slots=[SlotPlan(n, case) for n, case in sc.cases]))
            replaced = _plan.slot_devices(copy_ro, [n for n, f in fates.items() if f in ("live", "added")])
            m = Merging(same=same, other=other, fates=fates, replaced=replaced, created_at=sc.created_at, copy={})
            with kernel.tx(immediate=True):
                merging.run(kernel, assembled.modules, m)
                blocked = entry._recheck(assembled)
    finally:
        kernel.close()
    return Merged(result=result, copy=copy_path, m=m, blocked=blocked)


def write(path: Path, sql: str, args: tuple[object, ...] = ()) -> None:
    """Правка базы стороны до слияния."""
    kernel = Kernel(path)
    try:
        with kernel.tx(immediate=True):
            kernel.conn().execute(sql, args)
    finally:
        kernel.close()


def rows(path: Path, tables: tuple[str, ...], sql: str, args: tuple[object, ...] = ()) -> list[Any]:
    with open_ro(path) as db:
        return [tuple(r) for r in db.rows(tables, sql, args)]


def _one(db: Ro, tables: tuple[str, ...], sql: str, args: tuple[object, ...]) -> Any:
    row = db.one(tables, sql, args)
    return None if row is None else row[0]


def project(got: Merged, invites: dict[str, str]) -> dict[str, Any]:
    """Проекция результата в форме эталона по полям людей. На другой линии с читаемой живой записи копии на
    местах текущих слотов, которые перенос не занял, сюда не входят: их снимает обычный шаг модуля слотов
    (строку слота копии над ними снял его ранний шаг)."""
    taken = {new for _old, new in got.m.ids.pairs("device", "live")}
    gone = got.m.replaced - taken if not got.m.same and got.m.other is not None else frozenset()
    with open_ro(got.result) as db, open_ro(got.copy) as copy:
        made = {int(r["id"]): str(r["created_at"]) for r in db.rows(("clients",), "SELECT id, created_at FROM clients")}
        pubs = {int(r["id"]): str(r["public_key"]) for r in db.rows(("devices",), "SELECT id, public_key FROM devices")}
        profiles: dict[str, Any] = {}
        for c in db.rows(("clients",), "SELECT * FROM clients WHERE is_service = 0 ORDER BY id"):
            pid = c["participant_id"]
            tg = _one(db, ("identities",), "SELECT subject FROM identities WHERE participant_id = ? AND provider = "
                      "'telegram' ORDER BY id", (pid,)) if pid is not None else None
            code = _one(db, ("claims",), "SELECT code_sha256 FROM claims WHERE purpose = 'profile' AND target_id = ?",
                        (c["id"],))
            s = db.one(("client_subscription",), "SELECT * FROM client_subscription WHERE client_id = ?", (c["id"],))
            q = db.one(("client_quota",), "SELECT * FROM client_quota WHERE client_id = ?", (c["id"],))
            profiles[str(c["created_at"])] = {
                "id": c["id"], "name": c["name"], "tg": None if tg is None else int(tg),
                "device_limit": c["device_limit"], "kind": c["kind"],
                "block": _one(db, ("block_profile",), "SELECT reasons FROM block_profile WHERE profile_id = ?",
                              (c["id"],)) or 0,
                "active": c["activation_status"] == "active", "invite": invites.get(code) if code else None,
                "sub": None if s is None else {"start": s["period_start"], "end": s["period_end"],
                                               "kind": s["period_kind"], "status": s["status"],
                                               "notified": s["notified_thresholds"]},
                "quota": None if q is None else {"limit": q["traffic_limit"], "bonus": q["bonus_bytes"],
                                                 "granted": q["bonus_granted_month"], "notified": q["traffic_notified"]}}
        devices: dict[str, Any] = {}
        for d in db.rows(("devices",), "SELECT * FROM devices ORDER BY id"):
            if int(d["id"]) in gone:
                continue
            t = db.one(("device_traffic",), "SELECT * FROM device_traffic WHERE device_id = ?", (d["id"],))
            holder = d["holder_client_id"]
            devices[str(d["public_key"])] = {
                "id": d["id"], "name": d["name"], "owner": made.get(int(d["client_id"])),
                "holder": None if holder is None else made.get(int(holder)), "address": d["address"],
                "iface": d["iface"], "twin": None if d["twin_of"] is None else pubs.get(int(d["twin_of"])),
                "block": _one(db, ("block_device",), "SELECT reasons FROM block_device WHERE device_id = ?",
                              (d["id"],)) or 0,
                "traffic": None if t is None else {"limit": t["traffic_limit"], "rx": t["traffic_rx_month"],
                                                   "tx": t["traffic_tx_month"], "rx_period": t["traffic_rx_period"],
                                                   "tx_period": t["traffic_tx_period"], "rf_rx": t["rf_rx_month"],
                                                   "rf_tx": t["rf_tx_month"]}}
        admin = _one(db, ("clients", "participant_roles"), "SELECT c.created_at FROM clients c JOIN participant_roles r "
                     "ON r.participant_id = c.participant_id WHERE r.role = 'admin' AND c.is_service = 0", ())
        blocked = sorted(str(r[0]) for r in db.rows(("devices", "block_device"), "SELECT d.address FROM devices d "
                                                     "JOIN block_device b ON b.device_id = d.id WHERE b.reasons != 0"))
        lost = [{"device": x.device, "profile": made.get(x.profile_id), "address": x.address,
                 "pub": _one(copy, ("devices",), "SELECT public_key FROM devices WHERE address = ? AND name = ?",
                             (x.address, x.device))} for x in got.m.lost]
    return {"profiles": profiles, "devices": devices, "admin": admin, "blocked": blocked, "lost": lost}


def invites(sc: S.Scenario) -> dict[str, str]:
    return {sha(p.invite): p.invite for side in (sc.copy, sc.live) for p in side.profiles if p.invite}


def people_paths(want: dict[str, Any], have: dict[str, Any]) -> list[str]:
    """Пути полей людей для `corpus.diff`: поля профилей и устройств по обеим сторонам, администратор,
    закрытые адреса, не вставшие устройства."""
    out = list(PEOPLE)
    for part, fields in (("profiles", P_FIELDS), ("devices", D_FIELDS)):
        for k in set(want.get(part, {})) | set(have.get(part, {})):
            out += [f"{part}/{k}/{f}" for f in fields]
    return out


__all__ = ["D_FIELDS", "Merged", "NOW", "P_FIELDS", "fill", "invites", "merge", "people_paths", "project", "rows", "settings",
           "sha", "side_db", "write"]
