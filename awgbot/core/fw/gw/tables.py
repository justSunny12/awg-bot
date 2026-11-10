"""tables.py — таблицы шлюза со слов ядра и наборы с динамикой.

Таблицу защиты `inet awg_gw_guard` и таблицу локальной сети `inet awg_lan`
ставит генератор обвязки шлюза (`routing-gw-setup.sh`, юнит `awg-link-gw`);
core их не рендерит — читает (проверки, панель агента) и правит только наборы
с динамикой (`ssh_allow4`, `server4` — резолв имён DynDNS; `lan4` — подсеть
локального интерфейса), как у таблицы
хоста набор устройств администратора: одной транзакцией `flush set` +
`add element`, пересекающиеся и смежные подсети схлопнуты (nft отвергает
пересечения в наборе с `flags interval`). Тот же состав — ядро не трогается.
Чужая цепочка `ip filter FORWARD` — факт для вывода «чужой файервол режет
пересылку» и перечень наших разрешений в ней (прежняя обвязка iptables).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
from typing import Any, Final

from awgbot.common import timeouts
from awgbot.core.fw.model import Forward, GwCount, GwLanTable, GwPort, GwSet, GwTable
from awgbot.core.os.host import Host, tail
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, Addr4, IfName

log = logging.getLogger("awgbot.core")

FAMILY: Final = "inet"
TABLE: Final = "awg_gw_guard"
LAN_TABLE: Final = "awg_lan"
# наборы, которые правит агент между прогонами генератора: `ssh_allow4` и `server4` — резолв имён
# DynDNS, `lan4` — подсеть локального интерфейса (DHCP роутера мог её сменить); остальные — генератора
DYNAMIC_SETS: Final = frozenset({"ssh_allow4", "server4", "lan4"})
READ_S: Final = timeouts.LOCAL_READ - 1.0
APPLY_S: Final = timeouts.LOCAL_APPLY / 3
_SET_NAME: Final = re.compile(r"[a-z][a-z0-9_]{0,30}")
_ACCEPT: Final = re.compile(r'^-A FORWARD -(i|o) (\S+)(?: -m comment --comment "?awg-bot"?)? -j ACCEPT$')


def elem_str(el: Any) -> str:
    """Элемент набора из ответа nft → строка: адрес, «адрес/длина», имя, порт."""
    if isinstance(el, str):
        return el
    if isinstance(el, int):
        return str(el)
    if isinstance(el, dict):
        if isinstance(el.get("prefix"), dict):
            return f"{el['prefix'].get('addr')}/{el['prefix'].get('len')}"
        if "elem" in el:
            inner = el["elem"]
            return elem_str(inner.get("val") if isinstance(inner, dict) else inner)
        if "val" in el:
            return elem_str(el["val"])
    return ""


def norm_elem(e: str) -> str:
    """nft отдаёт /32 без маски и подсети с ней; сравниваем в одном виде."""
    try:
        net = ipaddress.ip_network(str(e), strict=False)
    except ValueError:
        return str(e)
    return str(net.network_address) if net.prefixlen == net.max_prefixlen else str(net)


def collapse(entries: Any) -> list[str]:
    """Схлопнуть пересекающиеся и смежные подсети (отдельно v4 и v6); не-адреса
    (имена) пропускаются."""
    v4: list[ipaddress.IPv4Network] = []
    v6: list[ipaddress.IPv6Network] = []
    for e in entries:
        try:
            net = ipaddress.ip_network(str(e), strict=False)
        except ValueError:
            continue
        if isinstance(net, ipaddress.IPv4Network):
            v4.append(net)
        else:
            v6.append(net)
    out = [norm_elem(str(n)) for n in ipaddress.collapse_addresses(v4)]
    return out + [norm_elem(str(n)) for n in ipaddress.collapse_addresses(v6)]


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
        doc = self._list(["list", "table", FAMILY, TABLE])
        return GwTable(False, (), (), (), (), ()) if doc is None else parse_table(doc)

    def lan_table(self) -> GwLanTable:
        doc = self._list(["-t", "list", "table", FAMILY, LAN_TABLE])
        return GwLanTable(False, (), (), 0, 0) if doc is None else parse_lan_table(doc)

    def forward(self) -> Forward:
        policy: str | None = None
        doc = self._list(["list", "chain", "ip", "filter", "FORWARD"])
        for item in doc or []:
            if isinstance(item, dict) and isinstance(item.get("chain"), dict):
                policy = str(item["chain"].get("policy") or "accept")
                break
        accepts: list[str] = []
        try:
            # `-w 2`: замок xtables ждём меньше срока программы — иначе «занят» приходил бы снятием по сроку
            done = self._host.run(["iptables", "-w", "2", "-S", "FORWARD"], timeout=READ_S, ok=range(256))
            if done.code == 0:
                for line in done.out.splitlines():
                    m = _ACCEPT.match(line.strip())
                    if m:
                        accepts.append(f"{m.group(1)}:{m.group(2)}")
            elif "xtables lock" in done.err:
                # не прочиталось — не «наших разрешений нет». Только по слову о замке: код 4 бывает и у
                # отказа по существу (таблица не того вида) — тот остался бы «не проверено» навсегда
                raise ApiError("busy", {"why": "xtables"})
        except ApiError as e:
            if e.name != "unavailable":
                raise                                     # срок, замок — «не узнать»: красной проверки по ним не будет
            # нет iptables — нет и прежних разрешений
        return Forward(policy, tuple(sorted(set(accepts))))

    # ── наборы с динамикой ───────────────────────────────────────────────────
    def set_put(self, name: str, elems: tuple[str, ...]) -> bool:
        if _SET_NAME.fullmatch(name) is None:
            raise invalid("name", "shape")
        if name not in DYNAMIC_SETS:
            raise invalid("name", "unknown")             # прочие наборы — генератора обвязки, агент их не правит
        want = set(collapse(elems))                   # имена (не адреса) в набор не идут — их резолвит агент
        table = self.table()
        live = next((s for s in table.sets if s.name == name), None)
        if not table.present or live is None:
            raise invalid("name", "absent")              # таблицы или набора нет (прежняя обвязка)
        if {norm_elem(e) for e in live.elems} == want:
            return False
        text = f"flush set {FAMILY} {TABLE} {name}\n"
        if want:
            text += f"add element {FAMILY} {TABLE} {name} {{ {', '.join(sorted(want))} }}\n"
        done = self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=text.encode("ascii"), ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"cmd": "nft", "why": "load", "code": done.code, "tail": tail(done.err or done.out)})
        log.info("файервол шлюза: набор %s — %d элементов", name, len(want))
        return True

    # ── хост ─────────────────────────────────────────────────────────────────
    def _list(self, args: list[str]) -> list[Any] | None:
        """Ответ `nft -j …` списком объектов; таблицы или цепочки нет (код 1) — None."""
        done = self._host.run(["nft", "-j", *args], timeout=READ_S, ok=(0, 1))
        if done.code != 0:
            return None
        try:
            doc = json.loads(done.out or "{}")
        except ValueError:
            raise ApiError("failed", {"cmd": "nft", "why": "output"}) from None
        items = doc.get("nftables") if isinstance(doc, dict) else None
        return items if isinstance(items, list) else []
