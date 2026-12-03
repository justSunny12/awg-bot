"""gw.py — маршруты шлюза: маршрут по умолчанию и политика «метка → аплинк».

Политику шлюза ставит генератор обвязки (`routing-gw-setup.sh`): правило по
метке без маски и маршрут по умолчанию своей таблицы в аплинк. Образа у службы
хоста нет — иначе она сняла бы правило генератора как чужое и поставила своё рядом;
служба хоста отвечает, что стоит, и по просьбе агента ставит недостающее в той же
форме, что генератор (его проверка `ip rule list | grep` узнаёт только её).

Здесь же — подсети и префиксы сегмента интерфейса со слов ядра: по ним агент шлюза
держит наборы `lan4` и `lan6` фильтра входа (DHCP и RA роутера меняют их без нас).
"""
from __future__ import annotations

import ipaddress
import json
import logging
from typing import Any, Final

from awgbot.common import timeouts
from awgbot.core.os.host import Host, exit_failed
from awgbot.core.route.model import DEFAULT_DEVS, KERNEL_TABLES, LINK_ROUTES, DefaultRoute, GwPolicy, Net6
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, Addr4, IfName, Net4

log = logging.getLogger("awgbot.core")

READ_S: Final = timeouts.LOCAL_READ - 1.0
PUT_S: Final = timeouts.LOCAL_APPLY / 6                # два `ip` на вызов — заметно короче класса «применение»
OUT_MAX: Final = 1 << 20
MULTICAST6: Final = ipaddress.IPv6Network("ff00::/8")
NO_DEV: Final = (0, 1, 2)                              # интерфейса нет: `ip` отвечает кодом, а не маршрутами
_NO_DEVICE: Final = ("Cannot find device", "does not exist")   # слова `ip` об отсутствующем интерфейсе (`LANG=C`)


def _via_of(hop: dict[str, Any]) -> str | None:
    """Шлюз записи маршрута: None — шлюза нет; "" — шлюз не IPv4 (via inet6)."""
    via = hop.get("gateway")
    if not via and isinstance(hop.get("via"), dict):       # via inet6 в маршруте v4
        via = hop["via"].get("host")
    if not via:
        return None
    try:
        return str(ipaddress.IPv4Address(str(via)))
    except ValueError:
        return ""


def default_route_of(routes: list[Any]) -> DefaultRoute:
    """Как VIA4 скрипта обвязки: первый шлюз, в том числе у первого следующего
    узла, только IPv4; нет шлюза или он не IPv4 — None."""
    dicts = [r for r in routes if isinstance(r, dict)]
    dev = next((str(r["dev"]) for r in dicts if SHAPES[IfName](r.get("dev"))), None)
    via: str | None = None
    for r in dicts:
        hops = [r, *(h for h in (r.get("nexthops") or []) if isinstance(h, dict))]
        found = next((v for v in (_via_of(h) for h in hops) if v is not None), None)
        if found is not None:
            via = found or None
            break
    return DefaultRoute(bool(dicts), IfName(dev) if dev else None, Addr4(via) if via else None)


def default_devs_of(routes: list[Any]) -> tuple[IfName, ...]:
    """Устройства всех записей маршрута по умолчанию, включая следующие узлы
    составного маршрута (у него устройства названы только там); имя не по
    форме — мимо, повторы — один раз."""
    out: list[IfName] = []
    for r in routes:
        if not isinstance(r, dict):
            continue
        for hop in (r, *(h for h in (r.get("nexthops") or []) if isinstance(h, dict))):
            dev = hop.get("dev")
            if SHAPES[IfName](dev) and dev not in out:
                out.append(IfName(str(dev)))
    return tuple(out[:DEFAULT_DEVS])


def fwmark_of(rule: dict[str, Any]) -> int:
    """Метка правила из `ip -j rule`: «0x1», с маской — «0x1/0xff»; нечитаемое — 0."""
    raw = str(rule.get("fwmark", "0")).split("/", 1)[0].strip()
    try:
        return int(raw, 0)
    except ValueError:
        return 0


class GwRoute:
    def __init__(self, host: Host) -> None:
        self._host: Final = host

    def default_route(self) -> DefaultRoute:
        return default_route_of(self._json(["route", "show", "default"], READ_S))

    def default_devs(self) -> tuple[IfName, ...]:
        return default_devs_of(self._json(["route", "show", "default"], READ_S))

    def link_routes(self, dev: IfName) -> tuple[Net4, ...]:
        out: list[Net4] = []
        for r in self._json(["route", "show", "dev", dev, "scope", "link"], READ_S, ok=NO_DEV):
            dst = r.get("dst") if isinstance(r, dict) else None
            if isinstance(dst, str) and "/" in dst and SHAPES[Net4](dst) and dst not in out:
                out.append(Net4(dst))
        return tuple(out[:LINK_ROUTES])

    def link_routes6(self, dev: IfName) -> tuple[Net6, ...]:
        """Префиксы сегмента: маршруты IPv6 интерфейса без следующего узла, кроме маршрута по
        умолчанию и мультикаста; только с длиной префикса, в записи без битов хоста."""
        out: list[Net6] = []
        # интерфейса нет — `ip` отвечает кодом 1 и словами о нём; иной отказ (нет прав, RTNETLINK) —
        # «не прочитать», а не «префиксов нет»: по пустому ответу агент снял бы `lan6`
        for r in self._json(["-6", "route", "show", "dev", dev], READ_S, ok=(0, 1), absent=_NO_DEVICE):
            if not isinstance(r, dict) or r.get("gateway") or r.get("via") or r.get("nexthops"):
                continue
            net = _net6(r.get("dst"))
            if net is not None and not net.subnet_of(MULTICAST6) and str(net) not in out:
                out.append(Net6(str(net)))
        return tuple(out[:LINK_ROUTES])

    def gw_policy(self, table: int, mark: int, uplink: IfName) -> GwPolicy:
        """Таблица — служебная таблица ядра: `invalid{path: table, why: range}` (и у постановки,
        которая начинается этим чтением): маршрут в аплинк в таблице 254 увёл бы весь трафик хоста."""
        if table in KERNEL_TABLES:
            raise invalid("table", "range")
        rules = self._json(["rule", "show"], READ_S)
        routes = self._json(["route", "show", "table", str(table)], READ_S, ok=(0, 2))
        return GwPolicy(any(isinstance(r, dict) and fwmark_of(r) == mark and str(r.get("table")) == str(table) for r in rules),
                        any(isinstance(r, dict) and r.get("dst") == "default" and r.get("dev") == uplink for r in routes))

    def gw_policy_put(self, table: int, mark: int, uplink: IfName) -> GwPolicy:
        have = self.gw_policy(table, mark, uplink)
        rule = route = False
        if not have.rule:
            rule = self._put(["rule", "add", "fwmark", str(mark), "lookup", str(table)], "правило по метке")
        if not have.route:
            route = self._put(["route", "replace", "default", "dev", uplink, "table", str(table)], f"маршрут в {uplink}")
        return GwPolicy(rule, route)

    def _put(self, argv: list[str], what: str) -> bool:
        try:
            self._host.run(["ip", *argv], timeout=PUT_S)
        except ApiError as e:
            log.warning("политика шлюза: %s не поставлен(о) — %s %r", what, e.name, e.data)
            return False
        log.info("политика шлюза: поставлено — %s", what)
        return True

    def _json(self, argv: list[str], timeout: float, *, ok: tuple[int, ...] = (0,),
              absent: tuple[str, ...] = ()) -> list[Any]:
        """`ip -j <argv>`: записи ответа. Код из `ok`, не 0, — пусто; `absent` названы — пусто
        только при этих словах ответа, иначе отказ `failed{why: exit}`."""
        done = self._host.run(["ip", "-j", *argv], timeout=timeout, ok=ok)
        if done.code != 0:
            if absent and not any(word in done.err for word in absent):
                raise exit_failed("ip", done)
            return []
        if len(done.out) > OUT_MAX:
            raise ApiError("failed", {"why": "output", "program": "ip"})
        try:
            got = json.loads(done.out or "[]")
        except ValueError:
            raise ApiError("failed", {"why": "output", "program": "ip"}) from None
        return got if isinstance(got, list) else []


def _net6(dst: object) -> ipaddress.IPv6Network | None:
    """Сеть IPv6 записи маршрута с длиной префикса (`dst`); иное (`default`, адрес без длины,
    не IPv6, биты хоста) — `None`."""
    if not isinstance(dst, str) or "/" not in dst or "%" in dst:
        return None
    try:
        net = ipaddress.ip_network(dst, strict=True)
    except ValueError:
        return None
    return net if isinstance(net, ipaddress.IPv6Network) else None
