"""snapshot.py — снимок состояния шлюза (слова `snap` и `delta`): закрытый перечень полей, потолки длин,
перечни значений.

Снимок отвечает на четыре вопроса сервера: что на шлюзе стоит из выданного (отпечатки документа, обвязка,
контракт линка), каков шлюз (версия, поколение AWG, адаптеры), что с его сетью (подсети соседей, выход наружу,
адрес в локальной сети, адрес, по которому он достучался до сервера) и сколько уведомлений ждёт в очереди
шлюза с ботом, администратор которого ещё не открыл диалог с ботом (`attn`; шлюз без бота очереди «ждут
прочтения» не держит и поля не шлёт). Вердиктов проверок шлюза в снимке нет: они остаются в его чате. `sanitize` — только
форма: решений стороны в ней нет. Дельта: значение `null` — «поле исчезло»; `rev` растёт на единицу.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping, cast

from awgbot.agent.wire.gwchan.doc import Print
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.link import clean_hex
from awgbot.agent.wire.quorum.words import VIEWS
from awgbot.proto.types import Max, Min

BUNDLE_FIELDS: Final = ("admin_ips", "lan_subnets", "lan_mode", "resolver", "peer_lan_nets")   # = link.snap_field(BUNDLE_KEYS)
FACT_FIELDS: Final = ("bundle", "link_contract", "mark_status", "agent_version", "awg_generation", "adapters", "cfg")
FIELDS: Final = FACT_FIELDS + ("peer_nets", "egress_ok", "lan_addr", "rev", "ts", "boot_id", "rsv", "quo", "attn",
                               "srv_ep")
CFG_PRINTS: Final = ("env", "link", "uplink", "mail", "bot", "admin", "server", "reserve", "quorum")   # + "gen"
ATTN_MAX: Final = 999
STR_MAX: Final = 512
LIST_MAX: Final = 64
RSV_SEEN: Final = ("ok", "suspect", "down", "absent")
# слова взгляда кворума `quo.w` — перечень `agent/wire/quorum` (импорт wire → wire), здесь не повторяется


@dataclass(frozen=True)
class Adapter:
    """Адаптер стороны на проводе: поставщик, короткое имя (идёт в ссылку), подпись."""
    p: Literal["telegram"]
    handle: Annotated[str, Max(32)]
    name: Annotated[str, Max(64)]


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
class RsvSnap:
    """Резерв глазами шлюза: связь с резервом, с какого момента, доля, открыта ли пересылка, состояние,
    чей шлюз основы."""
    seen: Literal["ok", "suspect", "down", "absent", ""]
    since: Annotated[str, Max(40)]
    gen: int
    open: bool
    state: Annotated[str, Max(16)]
    primary: Annotated[str, Max(16)]


@dataclass(frozen=True)
class QuoSnap:
    """Кворум глазами шлюза: слово взгляда (`agent/wire/quorum`), с какого момента, поколение состава, эпоха,
    поколение ключа, отпечаток многочлена и отданной точки (пусто — нет)."""
    w: Annotated[str, Max(8)]
    since: Annotated[str, Max(40)]
    g: int
    e: int
    q: int
    qf: Annotated[str, Max(16)] = ""
    pg: Annotated[str, Max(16)] = ""


@dataclass(frozen=True)
class Snapshot:
    """Снимок после `sanitize`; `None` у поля — шлюз его не назвал («не знаю»)."""
    bundle: Mapping[str, Annotated[str, Max(512)]] | None    # ключи BUNDLE_FIELDS
    link_contract: str | None
    mark_status: str | None
    agent_version: str | None
    awg_generation: int | None
    adapters: tuple[Adapter, ...] | None         # None — поля не было; () — бота нет
    cfg: CfgPrints | None
    peer_nets: PeerNetsSeen | None
    egress_ok: bool | None
    lan_addr: str | None                         # IPv4 или пусто
    boot_id: str | None
    ts: str | None
    rev: int | None
    rsv: RsvSnap | None
    quo: QuoSnap | None
    attn: Annotated[int, Min(0), Max(ATTN_MAX)] | None   # только у шлюза с ботом до /start администратора
    srv_ep: str | None                           # IPv4 без порта, одноадресный: где шлюз достучался до сервера (при свежем рукопожатии)


def sanitize(raw: Json) -> dict[str, Json]:
    """Принятое тело (`snap` или поля `delta`) → только поля `FIELDS`, строки с потолками, перечни значений;
    `srv_ep` — только одноадресный IPv4 (иное — поле отброшено, как без него); `null` — «поле исчезло»."""
    src = raw if isinstance(raw, dict) else {}
    out: dict[str, Json] = {}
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
    ad = src.get("adapters")
    if isinstance(ad, list):
        out["adapters"] = _adapters(ad)
    elif "adapters" in src and ad is None:
        out["adapters"] = None
    if "attn" in src:
        # число без содержания: целое в пределе — как есть, исчезло (дельта) — null, прочее отброшено
        n2 = src["attn"]
        if n2 is None or (isinstance(n2, int) and not isinstance(n2, bool) and 0 <= n2 <= ATTN_MAX):
            out["attn"] = n2
    if "srv_ep" in src:
        # адрес идёт в `Endpoint` документа слота: только одноадресный IPv4; исчез (дельта) — null, прочее — как без поля
        ep = src["srv_ep"]
        if ep is None:
            out["srv_ep"] = None
        elif _unicast(ep):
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
    elif "peer_nets" in src and pn is None:
        out["peer_nets"] = None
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
    elif "cfg" in src and cfg is None:
        out["cfg"] = None
    rsv = src.get("rsv")
    if isinstance(rsv, dict):
        seen = _str(rsv.get("seen", ""))
        out["rsv"] = {"seen": seen if seen in RSV_SEEN else "", "since": _str(rsv.get("since", ""))[:40],
                      "gen": _digits(rsv.get("gen")), "open": bool(rsv.get("open")),
                      "state": _str(rsv.get("state", ""))[:16], "primary": _str(rsv.get("primary", ""))[:16]}
    elif "rsv" in src and rsv is None:
        out["rsv"] = None
    quo = src.get("quo")
    if isinstance(quo, dict):
        w = _str(quo.get("w", ""))
        q: dict[str, Json] = {"w": w if w in VIEWS else "", "since": _str(quo.get("since", ""))[:40],
                              "g": _digits(quo.get("g")), "e": _digits(quo.get("e")), "q": _digits(quo.get("q"))}
        for key in ("qf", "pg"):
            p = _print16(quo.get(key))
            if p:
                q[key] = p
        out["quo"] = q
    elif "quo" in src and quo is None:
        out["quo"] = None
    return out


def of(stored: Mapping[str, Json]) -> Snapshot:
    """Хранимое (после `sanitize`) → тип."""
    bundle = stored.get("bundle")
    ad = stored.get("adapters")
    cfg = stored.get("cfg")
    pn = stored.get("peer_nets")
    rsv = stored.get("rsv")
    quo = stored.get("quo")
    return Snapshot(
        bundle={str(k): str(v) for k, v in bundle.items()} if isinstance(bundle, dict) else None,
        link_contract=_opt_str(stored.get("link_contract")), mark_status=_opt_str(stored.get("mark_status")),
        agent_version=_opt_str(stored.get("agent_version")), awg_generation=_int(stored.get("awg_generation")),
        adapters=tuple(Adapter(p="telegram", handle=str(a.get("handle") or ""), name=str(a.get("name") or ""))
                       for a in ad if isinstance(a, dict)) if isinstance(ad, list) else None,
        cfg=CfgPrints(gen=_int(cfg.get("gen")) or 0,
                      prints={s: str(cfg[s]) for s in CFG_PRINTS if isinstance(cfg.get(s), str)})
        if isinstance(cfg, dict) else None,
        peer_nets=PeerNetsSeen(ok=bool(pn.get("ok")), missing=_strs(pn.get("missing"))) if isinstance(pn, dict) else None,
        egress_ok=_opt_bool(stored.get("egress_ok")),
        lan_addr=_opt_str(stored.get("lan_addr")), boot_id=_opt_str(stored.get("boot_id")),
        ts=_opt_str(stored.get("ts")), rev=_int(stored.get("rev")),
        rsv=RsvSnap(seen=cast(Literal["ok", "suspect", "down", "absent", ""], str(rsv.get("seen") or "")),
                    since=str(rsv.get("since") or ""), gen=_digits(rsv.get("gen")), open=bool(rsv.get("open")),
                    state=str(rsv.get("state") or ""), primary=str(rsv.get("primary") or ""))
        if isinstance(rsv, dict) else None,
        quo=QuoSnap(w=str(quo.get("w") or ""), since=str(quo.get("since") or ""), g=_digits(quo.get("g")),
                    e=_digits(quo.get("e")), q=_digits(quo.get("q")), qf=str(quo.get("qf") or ""),
                    pg=str(quo.get("pg") or ""))
        if isinstance(quo, dict) else None,
        attn=_int(stored.get("attn")), srv_ep=_opt_str(stored.get("srv_ep")))


def pack(snap: Mapping[str, Json]) -> dict[str, Json]:
    """Сторона шлюза: только поля `FIELDS`."""
    return {k: snap[k] for k in FIELDS if k in snap}


_LAN_ADDR: Final = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}\Z")
_HANDLE: Final = re.compile(r"[A-Za-z0-9_]{1,32}")          # короткое имя бота — и только оно идёт в ссылку
_HEX16: Final = re.compile(r"[0-9a-f]{16}")
_ADAPTERS_MAX: Final = 4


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


def _digits(val: Json) -> int:
    """Целое ≥ 0 строкой или числом; иное — 0."""
    s = str(val if val is not None else "0") if isinstance(val, (int, str)) and not isinstance(val, bool) else ""
    return int(s) if s.isdigit() else 0


def _print16(val: Json) -> str:
    s = val.lower() if isinstance(val, str) else ""
    return s if _HEX16.fullmatch(s) else ""


def _adapters(raw: list[Json]) -> list[Json]:
    """Перечень адаптеров шлюза — до известных полей: поставщик из перечня, короткое имя — только то, что выдаёт
    поставщик (оно идёт в ссылку)."""
    out: list[Json] = []
    for item in raw[:_ADAPTERS_MAX]:
        if not isinstance(item, dict) or item.get("p") != "telegram":
            continue
        handle = _str(item.get("handle", ""))
        out.append({"p": "telegram", "handle": handle if _HANDLE.fullmatch(handle) else "",
                    "name": _str(item.get("name", ""))[:64]})
    return out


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
