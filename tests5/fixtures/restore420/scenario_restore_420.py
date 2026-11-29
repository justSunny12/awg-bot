"""Сценарий снятия эталонов восстановления из копии — исполняется КОДОМ тега v4.2.0.

Этот файл не тест текущего дерева: сборщик (build.py рядом) распаковывает тег во
временный каталог, кладёт файл в его tests/integration/ (описание scenarios.py —
рядом, под именем _restore420_scenarios.py) и запускает pytest тега отдельным
интерпретатором. Каждый тест — один сценарий описания:

  1. обе базы — схемой 4.2.0 (`Database.init_schema`), строки описания — в неё;
     файлы линков — в каталоги awg/ и root/ своей стороны (по ним план судит о
     ключах линка); нечитаемая живая база — файл не-базы;
  2. метка копии — `meta.gateways` тега по базе и файлам копии;
  3. план — `plan.plan` тега по метке и обеим базам; его линия и случаи слотов
     обязаны совпасть с описанием (описание не расходится с планировщиком);
  4. слияние — `merge.data.merge_same` / `merge_other` и, на другой линии,
     `merge.recheck.recheck`, ровно как `merge.run` тега;
  5. проекция итоговой базы — в $RESTORE420_OUT/<сценарий>.json (живость слотов —
     по ключам `routing_gw_<N>_*`).

Часы тега стоят на NOW описания, ADMIN_ID — администратор живого сервера
сценария: эталон от времени сборки не зависит.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
from pathlib import Path

import pytest

from awgbot.core import config
from awgbot.util import timeutil
from tests.integration import _restore420_scenarios as S

pytestmark = [pytest.mark.integration,
              pytest.mark.jrn_raw("базы сценария собираются и сливаются сырым соединением, как слияние тега")]

OUT = Path(os.environ["RESTORE420_OUT"])
NOW = timeutil.parse_iso(S.NOW)


def _link(side_dir: Path, slot) -> None:
    """Конфиги линка обеих сторон: пир сервера — шлюз, пир выданного шлюзу — сервер."""
    (side_dir / "awg" / f"{slot.link_if}.conf").write_text(
        f"[Interface]\nPrivateKey = {S.key(200 + slot.n)}\nListenPort = {slot.port}\n\n"
        f"[Peer]\nPublicKey = {slot.link_gw}\n", encoding="utf-8")
    (side_dir / "root" / f"gw-{slot.link_if}.conf").write_text(
        f"[Interface]\nPrivateKey = {S.key(210 + slot.n)}\n\n[Peer]\nPublicKey = {slot.link_vps}\n",
        encoding="utf-8")


def _fill(path: str, side) -> None:
    con = sqlite3.connect(path)
    try:
        for p in side.profiles:
            con.execute("INSERT INTO clients (id, tg_id, name, device_limit, block_reason, activation_status, "
                        "invite_code, is_service, created_at, routing_allowed, kind) VALUES (?,?,?,?,?,?,?,0,?,?,?)",
                        (p.id, p.tg, p.name, p.device_limit, p.block, "active" if p.active else "pending",
                         p.invite, p.created_at, int(p.routing), p.kind))
            con.execute("INSERT INTO client_subscription (client_id, period_start, period_end, period_kind, status, "
                        "notified_thresholds) VALUES (?,?,?,?,?,?)",
                        (p.id, p.sub.start, p.sub.end, p.sub.kind, p.sub.status, p.sub.notified))
            con.execute("INSERT INTO client_quota (client_id, traffic_limit, bonus_bytes, traffic_notified) "
                        "VALUES (?,?,?,?)", (p.id, p.traffic_limit, p.bonus, p.traffic_notified))
            for dom in p.domains:
                con.execute("INSERT INTO client_routing_domains (client_id, domain, added_at) VALUES (?,?,?)",
                            (p.id, dom, p.created_at))
        ids = {d.pub: d.id for d in side.devices}
        # is_gateway в 4.2.0 пуст с 2.24.0 (держит частичный уникальный индекс): устройство
        # слота — по таблице gateways
        for d in side.devices:
            con.execute("INSERT INTO devices (id, client_id, name, private_key, public_key, preshared_key, address, "
                        "block_reason, created_at, routing_on, iface, twin_of, is_gateway, holder_client_id) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (d.id, d.profile, d.name, S.key(d.id + 100), d.pub, S.key(d.id + 150), d.address, d.block,
                         d.created_at, int(d.routing), d.iface, ids[d.twin] if d.twin else None, 0, d.holder))
            con.execute("INSERT INTO device_traffic (device_id, traffic_limit, traffic_rx_month, traffic_tx_month) "
                        "VALUES (?,?,?,?)", (d.id, d.limit, d.rx, d.tx))
        for s in side.slots:
            con.execute("INSERT INTO gateways (id, device_id, link_if, link_port, link_cidr, label, created_at) "
                        "VALUES (?,?,?,?,?,?,?)", (s.n, ids[s.device], s.link_if, s.port, s.cidr, s.label,
                                                   s.created_at))
        state = dict(side.state)
        state["db_line"] = side.line
        if side.phrase:
            state["backup_passphrase"] = side.phrase
            state["backup_key"] = "DUMMY-key-" + side.phrase
        if side.removed:
            state["gw_removed"] = json.dumps([{"slot": n, "at": at} for n, at in side.removed])
        for n, up, told, down in side.liveness:            # живость слота у 4.2.0 — ключи состояния
            state[f"routing_gw_{n}_up_streak"] = str(up)
            state[f"routing_gw_{n}_announced"] = "1" if told else "0"
            state[f"routing_gw_{n}_down_since"] = down
        for k, v in state.items():
            con.execute("INSERT INTO server_state (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, v))
        con.commit()
    finally:
        con.close()


def _side(root: Path, side) -> str:
    from awgbot.infra.db import Database
    (root / "awg").mkdir(parents=True)
    (root / "root").mkdir()
    for s in side.slots:
        _link(root, s)
    path = str(root / "bot.db")
    if side.unreadable:
        Path(path).write_bytes(b"not a database at all")
        return path
    db = Database(path)
    db.init_schema()
    db.close()
    _fill(path, side)
    return path


# ── проекция итоговой базы ─────────────────────────────────────────────────

def project(path: str, admin_tg: int) -> dict:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        made = {r["id"]: r["created_at"] for r in con.execute("SELECT id, created_at FROM clients")}
        pubs = {r["id"]: r["public_key"] for r in con.execute("SELECT id, public_key FROM devices")}
        # устройство слота и его двойник — как _slot_devices слияния тега
        slot_devs = set()
        for g in con.execute("SELECT device_id FROM gateways"):
            slot_devs.add(g[0])
            slot_devs.update(r[0] for r in con.execute(
                "SELECT id FROM devices WHERE twin_of = ? OR id = (SELECT twin_of FROM devices WHERE id = ?)",
                (g[0], g[0])))
        profiles = {}
        for c in con.execute("SELECT * FROM clients WHERE is_service = 0 ORDER BY id"):
            s = con.execute("SELECT * FROM client_subscription WHERE client_id = ?", (c["id"],)).fetchone()
            q = con.execute("SELECT * FROM client_quota WHERE client_id = ?", (c["id"],)).fetchone()
            doms = [r[0] for r in con.execute("SELECT domain FROM client_routing_domains WHERE client_id = ? "
                                              "ORDER BY domain", (c["id"],))]
            profiles[c["created_at"]] = {
                "id": c["id"], "name": c["name"], "tg": c["tg_id"], "device_limit": c["device_limit"],
                "kind": c["kind"], "block": c["block_reason"], "active": c["activation_status"] == "active",
                "invite": c["invite_code"], "routing": bool(c["routing_allowed"]), "domains": doms,
                "sub": None if s is None else {"start": s["period_start"], "end": s["period_end"],
                                               "kind": s["period_kind"], "status": s["status"],
                                               "notified": s["notified_thresholds"]},
                "quota": None if q is None else {"limit": q["traffic_limit"], "bonus": q["bonus_bytes"],
                                                 "granted": q["bonus_granted_month"],
                                                 "notified": q["traffic_notified"]}}
        devices = {}
        for d in con.execute("SELECT * FROM devices ORDER BY id"):
            t = con.execute("SELECT * FROM device_traffic WHERE device_id = ?", (d["id"],)).fetchone()
            devices[d["public_key"]] = {
                "id": d["id"], "name": d["name"], "owner": made.get(d["client_id"]),
                "holder": made.get(d["holder_client_id"]) if d["holder_client_id"] is not None else None,
                "address": d["address"], "iface": d["iface"], "gateway": d["id"] in slot_devs,
                "twin": pubs.get(d["twin_of"]) if d["twin_of"] is not None else None,
                "block": d["block_reason"], "routing": bool(d["routing_on"]),
                "traffic": None if t is None else {"limit": t["traffic_limit"], "rx": t["traffic_rx_month"],
                                                   "tx": t["traffic_tx_month"], "rx_period": t["traffic_rx_period"],
                                                   "tx_period": t["traffic_tx_period"], "rf_rx": t["rf_rx_month"],
                                                   "rf_tx": t["rf_tx_month"]}}
        slots = {str(g["id"]): {"device": pubs.get(g["device_id"]), "link_if": g["link_if"], "port": g["link_port"],
                                "cidr": g["link_cidr"], "label": g["label"], "lan_subnets": g["lan_subnets"],
                                "lan_mode": g["lan_mode"], "preferred": g["preferred"]}
                 for g in con.execute("SELECT * FROM gateways ORDER BY id")}
        state = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM server_state ORDER BY key")}
        alive: dict = {}
        for k, v in state.items():
            got = re.fullmatch(r"routing_gw_([0-9]+)_(up_streak|announced|down_since)", k)
            if got:
                alive.setdefault(got.group(1), {})[got.group(2)] = v
        liveness = {n: {"up": int(v.get("up_streak") or 0), "announced": v.get("announced") == "1",
                        "down_since": v.get("down_since") or ""} for n, v in alive.items()}
        admin = con.execute("SELECT created_at FROM clients WHERE tg_id = ?", (admin_tg,)).fetchone()
        blocked = [r[0] for r in con.execute("SELECT address FROM devices WHERE block_reason != 0 ORDER BY address")]
        return {"profiles": profiles, "devices": devices, "slots": slots, "state": state, "liveness": liveness,
                "admin": admin[0] if admin is not None else None, "blocked": blocked}
    finally:
        con.close()


@pytest.mark.parametrize("name", [s.name for s in S.SCENARIOS])
def test_restore_420_golden(name, tmp_path, monkeypatch, fake_awg):
    from awgbot.domain.backup import meta as meta_mod
    from awgbot.domain.backup import plan as plan_mod
    from awgbot.domain.backup.merge import data, recheck
    from awgbot.infra.db import Database

    sc = S.by_name(name)
    monkeypatch.setattr(timeutil, "now", lambda: NOW)
    monkeypatch.setattr(config, "ADMIN_ID", sc.admin_tg)
    copy_db = _side(tmp_path / "copy", sc.copy)
    live_db = _side(tmp_path / "live", sc.live)
    db = Database(copy_db)
    try:
        gws = meta_mod.gateways(db, awg_dir=str(tmp_path / "copy" / "awg"), root_dir=str(tmp_path / "copy" / "root"))
    finally:
        db.close()
    meta = {"created_at": sc.created_at, "db_line": sc.copy.line, "gateways": gws}
    p = plan_mod.plan(meta, copy_db, live_db, awg_dir=str(tmp_path / "live" / "awg"),
                      root_dir=str(tmp_path / "live" / "root"), now=NOW)
    assert (p.line, tuple(sorted((s.slot, s.case) for s in p.slots))) == (sc.line, sc.cases), \
        "описание сценария расходится с планом тега"
    result = str(tmp_path / "result.db")
    out = {"moved": {}, "dead": set()}
    lost: list[dict] = []
    rechecked = None
    if p.same_line:
        data.merge_same(result, copy_db, live_db, p)
    else:
        lost = data.merge_other(result, copy_db, live_db, p, out)
        rechecked = recheck.recheck(result)
    with contextlib.closing(sqlite3.connect(result)) as con:
        made = {r[0]: r[1] for r in con.execute("SELECT id, created_at FROM clients")}
    doc = project(result, sc.admin_tg)
    doc.update({
        "plan": {"line": p.line, "empty": bool(p.empty), "cases": [[s.slot, s.case] for s in p.slots],
                 "replaced": list(p.replaced), "expired_now": p.expired_now},
        "lost": [{"device": d["device"], "profile": made.get(d["client_id"]), "address": d["address"],
                  "pub": d["pub"]} for d in lost],
        "dead": sorted(out["dead"]),
        "recheck": rechecked,
    })
    golden = {"scenario": name, "digest": S.digest(sc), "now": S.NOW, "projection": doc}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(golden, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                      encoding="utf-8")
