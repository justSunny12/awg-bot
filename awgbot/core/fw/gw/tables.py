"""tables.py — таблицы шлюза со слов ядра и наборы с динамикой.

Таблицу защиты `inet awg_gw_guard` и таблицу локальной сети `inet awg_lan`
ставит генератор обвязки шлюза (`routing-gw-setup.sh`, юнит `awg-link-gw`);
служба хоста их не рендерит — читает (проверки, панель агента) и правит только
наборы с динамикой (`GwDynSet`: `ssh_allow4` — список входа (IPv6 к SSH не пускается никто) и
адреса его имён; `tunnel_ssh4` — туннельные адреса списка; `server4` — адрес
сервера; `lan4`, `lan6` — сегмент локального интерфейса, DHCP и RA роутера
могли его сменить), как у таблицы хоста набор устройств администратора: одной
транзакцией `flush set` + `add element`. Пересечения схлопывает вызывающий
(nft отвергает их в наборе с `flags interval`), имён в составе нет — только
сети и адреса семейства набора. Тот же состав — ядро не трогается.
Чужая цепочка `ip filter FORWARD` — факт для вывода «чужой файервол режет
пересылку» и перечень наших разрешений в ней (их ставит скрипт обвязки меткой `awg-bot`); там же —
включена ли пересылка IPv4 в ядре (`ip_forward`).
"""
from __future__ import annotations

import ipaddress
import logging
import re
from typing import Any, Final, get_args

from awgbot.common import timeouts
from awgbot.core.fw._res import FAMILY, GW_GUARD, GW_LAN, IP_FORWARD
from awgbot.core.fw.model import (Forward, ForwardAccept, GwCount, GwDynSet, GwLanTable, GwPort, GwSet,
                                  GwTable)
from awgbot.core.fw.nftjson import elem_str, listing
from awgbot.core.os import xtables
from awgbot.core.os.host import Host, tail
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, Addr4, IfName

log = logging.getLogger("awgbot.core")

TABLE: Final = GW_GUARD
LAN_TABLE: Final = GW_LAN
DYNAMIC_SETS: Final = frozenset(get_args(GwDynSet))
TUNNEL_NETS: Final = "tunnel_nets4"             # подсети туннеля таблицы: `tunnel_ssh4` — только внутри них
TUNNEL_SSH: Final = "tunnel_ssh4"
READ_S: Final = timeouts.LOCAL_READ - 1.0
APPLY_S: Final = timeouts.LOCAL_APPLY / 3
_ACCEPT: Final = re.compile(r'^-A FORWARD -(i|o) (\S+)(?: -m comment --comment "?awg-bot"?)? -j ACCEPT$')
_ADDR_CHARS: Final = re.compile(r"[0-9A-Fa-f:./]+")   # ipaddress пускает scope id (%…) — в текст nft оно не идёт


def norm_elem(e: str) -> str:
    """nft отдаёт /32 без маски и подсети с ней; сравниваем в одном виде."""
    try:
        net = ipaddress.ip_network(str(e), strict=False)
    except ValueError:
        return str(e)
    return str(net.network_address) if net.prefixlen == net.max_prefixlen else str(net)


def parse_table(doc: list[Any]) -> GwTable:
    """Таблица защиты по ответу `nft -j list table`: наборы с составом, цепочки,
    в какие интерфейсы стоит маскарад (`oifname`), к каким адресам маскарад
    соседей (`ip saddr @peer_nets4 ip daddr <роутер> masquerade`), какой tcp
    dport держат правила про SSH (по цепочкам)."""
    sets: list[GwSet] = []
    chains: list[str] = []
    masq: set[str] = set()
    router: set[str] = set()
    ports: dict[str, int] = {}
    for item in doc:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("set"), dict):
            s = item["set"]
            sets.append(GwSet(str(s.get("name")), tuple(sorted({elem_str(e) for e in (s.get("elem") or [])} - {""}))))
        elif isinstance(item.get("chain"), dict):
            chains.append(str(item["chain"].get("name")))
        elif isinstance(item.get("rule"), dict):
            expr = item["rule"].get("expr") or []
            if any(isinstance(e, dict) and "masquerade" in e for e in expr):
                ip: dict[str, str] = {}
                for e in expr:
                    m = e.get("match") if isinstance(e, dict) else None
                    if not isinstance(m, dict):
                        continue
                    left = m.get("left") or {}
                    if isinstance(left, dict) and (left.get("meta") or {}).get("key") == "oifname":
                        masq.add(str(m.get("right")))
                    pl = (left.get("payload") or {}) if isinstance(left, dict) else {}
                    if pl.get("protocol") == "ip" and isinstance(m.get("right"), str):
                        ip[str(pl.get("field"))] = m["right"]
                if ip.get("saddr") == "@peer_nets4" and ip.get("daddr"):
                    router.add(ip["daddr"])
            for e in expr:
                m = e.get("match") if isinstance(e, dict) else None
                if not isinstance(m, dict):
                    continue
                left = m.get("left") or {}
                pl = (left.get("payload") or {}) if isinstance(left, dict) else {}
                if pl.get("field") == "dport" and pl.get("protocol") == "tcp" and isinstance(m.get("right"), int):
                    ports[str(item["rule"].get("chain"))] = int(m["right"])
    return GwTable(True, tuple(sets), tuple(chains),
                   tuple(IfName(x) for x in sorted(masq) if SHAPES[IfName](x)),
                   tuple(Addr4(x) for x in sorted(router) if SHAPES[Addr4](x)),
                   tuple(GwPort(c, p) for c, p in sorted(ports.items())))


def parse_lan_table(doc: list[Any]) -> GwLanTable:
    """Таблица локальной сети по терсному ответу (`-t`, без элементов наборов):
    наборы с числом элементов (0 — терсный ответ их не несёт), цепочки, счётчик
    «из локальной сети наружу» (первое правило со счётчиком в prerouting) и
    «DNS с роутера» (input)."""
    sets: list[GwCount] = []
    chains: list[str] = []
    counters: dict[str, int] = {}
    for item in doc:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("set"), dict):
            s = item["set"]
            sets.append(GwCount(str(s.get("name")), len(s.get("elem") or [])))
        elif isinstance(item.get("chain"), dict):
            chains.append(str(item["chain"].get("name")))
        elif isinstance(item.get("rule"), dict):
            r = item["rule"]
            chain = str(r.get("chain", ""))
            if chain in counters:
                continue
            for e in r.get("expr") or []:
                if isinstance(e, dict) and "counter" in e:
                    counters[chain] = int((e.get("counter") or {}).get("packets") or 0)
                    break
    return GwLanTable(True, tuple(sets), tuple(chains), counters.get("prerouting", 0), counters.get("input", 0))


class GwTables:
    def __init__(self, host: Host) -> None:
        self._host: Final = host

    # ── чтения ───────────────────────────────────────────────────────────────
    def table(self) -> GwTable:
        doc = listing(self._host, ["list", "table", FAMILY, TABLE], READ_S)
        return GwTable(False, (), (), (), (), ()) if doc is None else parse_table(doc)

    def lan_table(self) -> GwLanTable:
        doc = listing(self._host, ["-t", "list", "table", FAMILY, LAN_TABLE], READ_S)
        return GwLanTable(False, (), (), 0, 0) if doc is None else parse_lan_table(doc)

    def forward(self) -> Forward:
        policy: str | None = None
        doc = listing(self._host, ["list", "chain", "ip", "filter", "FORWARD"], READ_S)
        for item in doc or []:
            if isinstance(item, dict) and isinstance(item.get("chain"), dict):
                policy = str(item["chain"].get("policy") or "accept")
                break
        accepts: set[tuple[str, str]] = set()
        try:
            # замок xtables занят — отказ `busy`: не прочиталось — не «наших разрешений нет»
            done = xtables.run(self._host, ["-S", "FORWARD"], timeout=READ_S, ok=range(256))
            if done.code == 0:
                for line in done.out.splitlines():
                    m = _ACCEPT.match(line.strip())
                    if m and SHAPES[IfName](m.group(2)):
                        accepts.add(("in" if m.group(1) == "i" else "out", m.group(2)))
        except ApiError as e:
            if e.name != "unavailable":
                raise                                     # срок, замок — «не узнать»: красной проверки по ним не будет
            # нет iptables — нет и прежних разрешений
        return Forward("DROP" if policy == "drop" else "ACCEPT" if policy is not None else None,
                       tuple(ForwardAccept("in" if d == "in" else "out", IfName(i)) for d, i in sorted(accepts)),
                       self.ip_forward())

    def ip_forward(self) -> bool | None:
        """Пересылка IPv4 в ядре: «1» — включена, «0» — выключена; файл не прочитан или иное — `None`
        (вывод «транзита нет» по непрочитанному был бы ложной тревогой)."""
        try:
            word = self._host.read(IP_FORWARD, limit=64).decode("ascii", "replace").strip()
        except (OSError, ApiError):
            return None
        return True if word == "1" else False if word == "0" else None

    # ── наборы с динамикой ───────────────────────────────────────────────────
    def set_put(self, name: str, elems: tuple[str, ...]) -> bool:
        if name not in DYNAMIC_SETS:
            raise invalid("name", "unknown")             # прочие наборы — генератора обвязки, агент их не правит
        version = 6 if name.endswith("6") else 4
        want = {_member(e, version, f"elems.{i}") for i, e in enumerate(elems)}
        table = self.table()
        live = next((s for s in table.sets if s.name == name), None)
        if not table.present or live is None:
            raise invalid("name", "absent")              # таблицы или набора нет (обвязка выставлена не целиком)
        if name == TUNNEL_SSH:
            inside(want, next((s.elems for s in table.sets if s.name == TUNNEL_NETS), ()), "elems")
        if {norm_elem(e) for e in live.elems} == want:
            return False
        text = f"flush set {FAMILY} {TABLE} {name}\n"
        if want:
            text += f"add element {FAMILY} {TABLE} {name} {{ {', '.join(sorted(want))} }}\n"
        done = self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=text.encode("ascii"), ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"why": "load", "program": "nft", "code": done.code,
                                      "detail": tail(done.err or done.out)})
        log.info("файервол шлюза: набор %s — %d элементов", name, len(want))
        return True


def _member(text: str, version: int, path: str) -> str:
    """Элемент набора: сеть или адрес нужного семейства, в виде, который печатает nft. Иное —
    `invalid{why: shape}`: имя, адрес другого семейства, зона IPv6."""
    try:
        net = ipaddress.ip_network(str(text), strict=False)
    except ValueError:
        raise invalid(path, "shape") from None
    if net.version != version or _ADDR_CHARS.fullmatch(str(text)) is None:
        raise invalid(path, "shape")
    return norm_elem(str(net))


def inside(members: set[str] | tuple[str, ...], nets: tuple[str, ...], path: str) -> None:
    """Каждый элемент — целиком внутри одной из сетей `nets` (IPv4); иначе `invalid{why: range}`:
    туннельный адрес списка входа вне подсетей туннеля открыл бы sshd не туннелю."""
    within = [n for n in (_net4(x) for x in nets) if n is not None]
    for m in members:
        net = _net4(m)
        if net is None or not any(net.subnet_of(n) for n in within):
            raise invalid(path, "range")


def _net4(text: str) -> ipaddress.IPv4Network | None:
    try:
        net = ipaddress.ip_network(str(text), strict=False)
    except ValueError:
        return None
    return net if isinstance(net, ipaddress.IPv4Network) else None
