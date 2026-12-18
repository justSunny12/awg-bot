"""snapshot.py — снимок состояния шлюза (слова `snap` и `delta`): закрытый перечень полей, потолки длин,
перечни значений.

Снимок называет стоящее на шлюзе (отпечатки документа, обвязка, контракт линка), версию и поколение AWG,
состояние сети (подсети соседей, выход наружу, адрес в локальной сети и адрес, по которому шлюз достучался до
сервера). Вердикты проверок целиком остаются на шлюзе. `sanitize` проверяет форму. Дельта: значение `null` —
«поле исчезло»; `rev` растёт на единицу.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Annotated, Final, Mapping

from awgbot.agent.wire.gwchan.doc import Print
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.link import clean_hex

from awgbot.proto.types import Max, Min

BUNDLE_FIELDS: Final = ("admin_ips", "lan_subnets", "lan_mode", "resolver", "peer_lan_nets")   # = link.snap_field(BUNDLE_KEYS)
FACT_FIELDS: Final = ("bundle", "link_contract", "mark_status", "agent_version", "awg_generation", "cfg")
FIELDS: Final = FACT_FIELDS + ("peer_nets", "egress_ok", "lan_addr", "rev", "ts", "boot_id", "srv_ep")
CFG_PRINTS: Final = ("env", "link", "uplink", "mail", "watch", "bot", "admin", "server")   # + "gen"
STR_MAX: Final = 512
LIST_MAX: Final = 64


@dataclass(frozen=True)
class CfgPrints:
    """Поле `cfg`: поколение последнего применённого документа и отпечатки разделов по стоящему (пусто —
    заглушка; раздела, которого шлюз не назвал, — нет ключа)."""
    gen: Annotated[int, Min(0)]
    prints: Mapping[str, Print]


@dataclass(frozen=True)
class PeerNetsSeen:
    """Подсети соседей на шлюзе: все ли встали и каких нет."""
    ok: bool
    missing: tuple[Annotated[str, Max(64)], ...]


@dataclass(frozen=True)
class Snapshot:
    """Снимок после `sanitize`; `None` у поля — шлюз его не назвал («не знаю»)."""
    bundle: Mapping[str, Annotated[str, Max(512)]] | None    # ключи BUNDLE_FIELDS
    link_contract: str | None
    mark_status: str | None
    agent_version: str | None
    awg_generation: int | None
    cfg: CfgPrints | None
    peer_nets: PeerNetsSeen | None
    egress_ok: bool | None
    lan_addr: str | None                         # IPv4 или пусто
    boot_id: str | None
    ts: str | None
    rev: int | None
    srv_ep: str | None                           # IPv4 без порта, одноадресный: где шлюз достучался до сервера (при свежем рукопожатии)


def sanitize(raw: Json) -> dict[str, Json]:
    """Принятое тело (`snap` или поля `delta`) → только поля `FIELDS`, строки с потолками, перечни значений;
    `srv_ep` — только одноадресный IPv4 (иное — поле отброшено, как без него); `null` у любого поля — «поле
    исчезло» и остаётся `null`."""
    src = raw if isinstance(raw, dict) else {}
    # null — «поле исчезло» (дельта): так и едет дальше, приведение формы его не трогает
    out: dict[str, Json] = {k: None for k in FIELDS if k in src and src[k] is None}
    src = {k: v for k, v in src.items() if v is not None}
    bundle = src.get("bundle")
    if isinstance(bundle, dict):
        out["bundle"] = {k: _str(bundle.get(k, "")) for k in BUNDLE_FIELDS}
    for key in ("link_contract", "mark_status", "agent_version", "boot_id", "ts"):
        if key in src:
            out[key] = _str(src[key])
    if "awg_generation" in src:
        n = _int(src["awg_generation"])
        if n is not None:
            out["awg_generation"] = n
    if "srv_ep" in src:
        # адрес идёт в `Endpoint` документа слота: только одноадресный IPv4, прочее — как без поля
        ep = src["srv_ep"]
        if _unicast(ep):
            out["srv_ep"] = _unicast(ep)
    if "egress_ok" in src:
        val = src["egress_ok"]
        out["egress_ok"] = val if isinstance(val, bool) else None
    if "lan_addr" in src:
        # адрес уходит в команды для роутера: только IPv4 как есть, иначе пусто
        addr = _str(src["lan_addr"]).strip()
        out["lan_addr"] = addr if _LAN_ADDR.match(addr) else ""
    pn = src.get("peer_nets")
    if isinstance(pn, dict):
        missing = pn.get("missing")
        out["peer_nets"] = {"ok": bool(pn.get("ok")),
                            "missing": [_str(x)[:64] for x in missing[:LIST_MAX]] if isinstance(missing, list) else []}
    if "rev" in src:
        rev = _int(src["rev"])
        if rev is not None:
            out["rev"] = rev
    cfg = src.get("cfg")
    if isinstance(cfg, dict):
        # отпечатки — только hex по 16 знаков, поколение — целое: сверка не получит ничего, кроме того, что умеет
        # сравнивать; раздела, которого шлюз не назвал, — нет ключа
        out["cfg"] = {"gen": _int(cfg.get("gen") or 0) or 0,
                      **{s: clean_hex(cfg.get(s), 16) for s in CFG_PRINTS if s in cfg}}
    return out


def of(stored: Mapping[str, Json]) -> Snapshot:
    """Хранимое (после `sanitize`) → тип."""
    bundle = stored.get("bundle")
    cfg = stored.get("cfg")
    pn = stored.get("peer_nets")
    return Snapshot(
        bundle={str(k): str(v) for k, v in bundle.items()} if isinstance(bundle, dict) else None,
        link_contract=_opt_str(stored.get("link_contract")), mark_status=_opt_str(stored.get("mark_status")),
        agent_version=_opt_str(stored.get("agent_version")), awg_generation=_int(stored.get("awg_generation")),
        cfg=CfgPrints(gen=_int(cfg.get("gen")) or 0,
                      prints={s: str(cfg[s]) for s in CFG_PRINTS if isinstance(cfg.get(s), str)})
        if isinstance(cfg, dict) else None,
        peer_nets=PeerNetsSeen(ok=bool(pn.get("ok")), missing=_strs(pn.get("missing"))) if isinstance(pn, dict) else None,
        egress_ok=_opt_bool(stored.get("egress_ok")),
        lan_addr=_opt_str(stored.get("lan_addr")), boot_id=_opt_str(stored.get("boot_id")),
        ts=_opt_str(stored.get("ts")), rev=_int(stored.get("rev")),
        srv_ep=_opt_str(stored.get("srv_ep")))


def pack(snap: Mapping[str, Json]) -> dict[str, Json]:
    """Обе стороны канала: только поля `FIELDS`."""
    return {k: snap[k] for k in FIELDS if k in snap}


_LAN_ADDR: Final = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}\Z")


def _str(val: Json) -> str:
    return str(val)[:STR_MAX] if isinstance(val, (str, int)) and not isinstance(val, bool) else ""


def _strs(val: Json) -> tuple[str, ...]:
    return tuple(x for x in val if isinstance(x, str)) if isinstance(val, list) else ()


def _opt_bool(val: Json) -> bool | None:
    return val if isinstance(val, bool) else None


def _opt_str(val: Json) -> str | None:
    return val if isinstance(val, str) else None


def _int(val: Json) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    try:
        return int(val) if isinstance(val, str) else None
    except ValueError:
        return None


def _unicast(ip: Json) -> str:
    """Одноадресный IPv4, куда можно стучаться; иначе пусто (не адрес, `0.0.0.0`, петля, многоадресный,
    зарезервированный блок; частные сети годятся — сервер за NAT площадки живёт в них)."""
    if not isinstance(ip, str):
        return ""
    try:
        a = ipaddress.IPv4Address(ip.strip())
    except ValueError:
        return ""
    if a.is_unspecified or a.is_loopback or a.is_multicast or a.is_reserved:
        return ""
    return str(a)
