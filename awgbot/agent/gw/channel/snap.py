"""snap.py — снимок шлюза на провод: тип `wire.gwchan.snapshot.Snapshot` → тело слова, дельта между снимками.

Поле `None` у типа — «шлюз его не назвал»: на провод не идёт (в дельте пропавшее поле — `null`). `rev`, `ts` и
`boot_id` в сравнение не идут: первые два меняются всегда, третий — только вместе с новой сессией, которая и так
начинается с полного снимка. Пустая дельта — по каналу не уходит ничего: обычное состояние канала на дни.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.snapshot import Snapshot

SKIP: Final = ("rev", "ts", "boot_id")


def to_wire(s: Snapshot) -> dict[str, Json]:
    """Тело снимка без `rev` (его ставит канал)."""
    out: dict[str, Json] = {}
    if s.bundle is not None:
        out["bundle"] = {str(k): str(v) for k, v in s.bundle.items()}
    for key, val in (("link_contract", s.link_contract), ("mark_status", s.mark_status),
                     ("agent_version", s.agent_version), ("lan_addr", s.lan_addr), ("boot_id", s.boot_id),
                     ("ts", s.ts), ("srv_ep", s.srv_ep)):
        if val is not None:
            out[key] = val
    if s.awg_generation is not None:
        out["awg_generation"] = s.awg_generation
    if s.adapters is not None:
        out["adapters"] = [{"p": a.p, "handle": a.handle, "name": a.name} for a in s.adapters]
    if s.cfg is not None:
        out["cfg"] = {"gen": s.cfg.gen, **{str(k): str(v) for k, v in s.cfg.prints.items()}}
    if s.peer_nets is not None:
        out["peer_nets"] = {"ok": s.peer_nets.ok, "missing": list[Json](s.peer_nets.missing)}
    if s.egress_ok is not None:
        out["egress_ok"] = s.egress_ok
    if s.rsv is not None:
        r = s.rsv
        out["rsv"] = {"seen": r.seen, "since": r.since, "gen": r.gen, "open": r.open, "state": r.state,
                      "primary": r.primary}
    if s.quo is not None:
        q = s.quo
        quo: dict[str, Json] = {"w": q.w, "since": q.since, "g": q.g, "e": q.e, "q": q.q}
        if q.qf:
            quo["qf"] = q.qf
        if q.pg:
            quo["pg"] = q.pg
        out["quo"] = quo
    if s.attn is not None:
        out["attn"] = s.attn
    return out


def delta(prev: Mapping[str, Json], cur: Mapping[str, Json]) -> dict[str, Json]:
    """Что изменилось между отправленным и нынешним; исчезнувшее поле — `null` (функцию выключили — вердикта нет)."""
    out: dict[str, Json] = {k: v for k, v in cur.items() if k not in SKIP and v != prev.get(k)}
    for key in prev:
        if key not in cur and key not in SKIP:
            out[key] = None
    return out


__all__ = ["SKIP", "delta", "to_wire"]
