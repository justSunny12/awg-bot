"""reads.py — что агент видит на хосте шлюза: линк, аплинк, юнит, таблица — по одному чтению службы хоста.

Каждое чтение отдаёт значение, а не бросает: панель обязана рисоваться и на полумёртвом шлюзе. Отказ службы
хоста — «не узнать» (`None`, `unknown`), а не отрицательный факт; исключение — `iface.show` линка: интерфейса в
ядре нет (`failed`) — это и есть «линк лежит», как монитор считал всегда.
"""
from __future__ import annotations

from datetime import datetime
from typing import Final

from awgbot.agent.gw.host._host import Host
from awgbot.agent.gw.host.model import (UPLINK_STALE_S, Handshake, Link, Mark, NamedSet, Plumbing, SshPort, Table,
                                        UnitState, Uplink)
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import prints, wgconf
from awgbot.common import nets, srvaddr
from awgbot.core.fw.model import GwTable
from awgbot.core.link.model import Conf, GwEnv, GwState
from awgbot.core.route.model import DefaultRoute
from awgbot.core.unit.model import UnitState as CoreUnit
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Addr4, Bytes, IfAddr4, IfName, Moment, Net4, Port, Seconds

LINK_IF: Final = "awglink"             # интерфейс линка, пока юнит обвязки его не назвал (как у скрипта обвязки)
RSV_IF: Final = "awgrsv"               # линк к резерву: аплинком не бывает
UPLINK_TABLE: Final = 100              # политика «Telegram → аплинк»: таблица и метка — как у скрипта обвязки
TG_MARK: Final = 1
TOKEN_MAX: Final = 64
CHAINS: Final = ("input", "tunnel_in", "forward", "postrouting", "output")   # цепочки таблицы `awg_gw_guard`
_ACTIVE: Final[dict[str, UnitState]] = {"active": "active", "reloading": "active", "activating": "activating",
                                        "inactive": "inactive", "deactivating": "inactive", "failed": "failed"}
_ENABLED: Final = ("enabled", "enabled-runtime", "static", "indirect", "generated", "transient", "alias")


def token(value: object) -> str:
    return str(value)[:TOKEN_MAX]


def moment_of(clock: Clock, epoch: int) -> Moment:
    return clock.moment(datetime.fromtimestamp(int(epoch), tz=STORE_TZ))


# ── юнит и параметры обвязки ─────────────────────────────────────────────────
def state(host: Host) -> GwState | None:
    try:
        return host.gw_state()
    except HostRefused:
        return None


def env(host: Host) -> GwEnv | None:
    try:
        return host.gw_env()
    except HostRefused:
        return None


def link_if(gw_env: GwEnv | None) -> str:
    return str(gw_env.link_if) if gw_env is not None and gw_env.link_if else LINK_IF


def unit(host: Host) -> CoreUnit | None:
    """Юнит обвязки со слов systemd; служба хоста или systemd не ответили — `None`."""
    try:
        got = host.unit_state()
    except HostRefused:
        return None
    return got if (got.active or got.file_state or got.result) else None


def unit_state(got: CoreUnit | None) -> UnitState:
    return "unknown" if got is None else _ACTIVE.get(str(got.active), "unknown")


def enabled_of(got: CoreUnit) -> bool:
    """Как код 0 у `systemctl is-enabled`: включён, в том числе статически или через другой юнит."""
    return str(got.file_state) in _ENABLED


LinkFacts = tuple[str | None, str | None, str | None]     # (штамп договора, отпечаток раздела `link`, хост Endpoint)
UNREAD: Final[LinkFacts] = (None, None, None)


def plumbing(st: GwState | None, unit_now: UnitState, enabled: bool | None, *,
             lan: tuple[tuple[Net4, ...] | None, tuple[str, ...] | None] = (None, None),
             link: LinkFacts = UNREAD) -> Plumbing:
    mark: Mark = st.mark if st is not None and st.applied else "unknown"
    lan4, lan6 = lan
    contract_, print_, host_ = link
    return Plumbing(unit=unit_now, enabled=enabled, mark=mark, lan_addr=st.lan_addr if st else None,
                    router=st.router if st else None, current=bool(st and st.current),
                    installed=bool(st and st.installed),
                    lan_if=IfName(str(st.lan_if)) if st is not None and st.lan_if else None,
                    lan_fail=str(st.lan_fail) if st is not None else None,
                    lan_nets=lan4, lan_nets6=lan6, contract=contract_, link_print=print_, link_host=host_)


# ── подсети интерфейса маршрута по умолчанию, штамп договора линка ──────────
def lan_nets(host: Host, route: DefaultRoute | None) -> tuple[tuple[Net4, ...] | None, tuple[str, ...] | None]:
    """(подсети IPv4, префиксы IPv6) интерфейса маршрута по умолчанию — внешнего интерфейса шлюза. Маршрут не
    прочитан — оба «не узнать»; маршрута нет — подсетей IPv4 нет, сегмента IPv6 нет («не узнать»: набор `lan6`
    тогда не трогают, как и прежде); отказ одного из двух чтений — «не узнать» только у него."""
    if route is None:
        return None, None
    if not route.present or not route.dev:
        return (), None
    dev = str(route.dev)
    v4: tuple[Net4, ...] | None
    v6: tuple[str, ...] | None
    try:
        v4 = tuple(Net4(str(n)) for n in host.link_routes(dev))
    except HostRefused:
        v4 = None
    try:
        v6 = tuple(str(n) for n in host.link_routes6(dev))
    except HostRefused:
        v6 = None
    return v4, v6


def link_facts(host: Host) -> LinkFacts:
    """Несекретное о стоящем конфиге линка одним его чтением: штамп договора из шапки, отпечаток раздела `link` тем
    же правилом, что у снимка (`prints.link_print` текста конфига), хост `Endpoint` без порта. Конфига нет — все
    три `""`; не прочитан — все три `None`. Сам конфиг (с ключами) из обхода никуда не уходит."""
    try:
        conf = host.gw_link_get("link")
    except HostRefused:
        return UNREAD
    if conf is None:
        return "", "", ""
    ep, _port = conf_endpoint(conf)
    return str(conf.stamp), prints.link_print(wgconf.from_lines(conf)), ep[:253]


# ── таблица ──────────────────────────────────────────────────────────────────
def table(host: Host) -> tuple[Table | None, bool]:
    """Таблица `awg_gw_guard` одним чтением: (таблица или `None`, не прочиталась ли)."""
    try:
        got = host.gw_table()
    except HostRefused:
        return None, True
    return (table_of(got) if got.present else None), False


def table_of(t: GwTable) -> Table:
    chains = tuple(token(c) for c in t.chains)
    # цепочка правила — часть факта: вход из туннеля (`tunnel_in`) и переход снаружи (`input`) — разные правила
    ports = tuple(SshPort(token(p.chain), Port(int(p.port))) for p in t.ssh_ports if 0 < int(p.port) < 65536)
    jump = "ssh_in" in chains and any(p.chain == "input" for p in ports)
    return Table(present=True, chains=chains,
                 sets=tuple(NamedSet(token(s.name), tuple(token(e) for e in s.elems)) for s in t.sets),
                 masq_ifaces=tuple(t.masq_ifaces), router_masq=tuple(t.router_masq), ssh_ports=ports,
                 ssh_filter=jump)


def set_items(tab: Table | None, name: str) -> frozenset[str]:
    if tab is None:
        return frozenset()
    return next((frozenset(s.items) for s in tab.sets if s.name == name), frozenset())


# ── интерфейсы ───────────────────────────────────────────────────────────────
def endpoint_host(host: Host, iface: str) -> str:
    """Хост адреса второй стороны первого пира интерфейса, у которого он есть; не узнать — пусто."""
    try:
        peers = host.show(iface)
    except HostRefused:
        return ""
    for p in peers:
        if p.endpoint:
            return srvaddr.split(p.endpoint)[0]
    return ""


def uplink_named(word: str) -> str:
    """Проверка владельца настройки `app.gateway.uplink_interface`: пусто — определять самому; иначе имя
    интерфейса (`IfName`: с буквы или цифры, до 15 знаков из букв, цифр, `_`, `.`, `-`) — его же в файл; не по
    форме — `invalid{why: uplink_interface}`."""
    name = str(word).strip()
    if name and not SHAPES[IfName](name):
        raise ApiError("invalid", {"why": "uplink_interface"})
    return name


def forced(value: object) -> str:
    """Принятое значение настройки явного аплинка; не по форме (файл правили руками мимо проверки) — не задано."""
    name = str(value or "").strip()
    return name if name and SHAPES[IfName](name) else ""


def uplink_if(host: Host, st: GwState | None, link: str, named: str = "") -> str:
    """Туннель-аплинк к серверу: заданный настройкой (`named`); иначе тот, что решил скрипт обвязки при
    применении; иначе интерфейс AWG с тем же хостом второй стороны, что у линка (тот же сервер); иначе единственный
    не-линк. Не нашли — пусто."""
    if named:
        return named
    if st is not None and st.uplink_if:
        return str(st.uplink_if)
    try:
        names = [str(n) for n in host.names() if str(n) not in (link, RSV_IF)]
    except HostRefused:
        return ""
    link_host = endpoint_host(host, link)
    same = [n for n in names if link_host and endpoint_host(host, n) == link_host]
    if len(same) == 1:
        return same[0]
    if len(names) == 1:
        return names[0]
    return ""


def uplink_if_strict(host: Host, named: str = "") -> str:
    """Интерфейс аплинка тем же правилом, что `uplink_if`, но «не узнать» — отказ, а не пусто: живое чтение для
    решения, где пусто значит «аплинка нет». Задан настройкой (`named`) — он, без чтений. Итог прогона не прочитан,
    а перебор интерфейсов аплинка не нашёл — отказ того чтения; интерфейсы не прочитаны — их отказ."""
    if named:
        return named
    try:
        st: GwState | None = host.gw_state()
        refused: HostRefused | None = None
    except HostRefused as e:
        st, refused = None, e
    if st is not None and st.uplink_if:
        return str(st.uplink_if)
    link = link_if(env(host))
    names = [str(n) for n in host.names() if str(n) not in (link, RSV_IF)]   # не ответила — отказ общей формы
    link_host = endpoint_host(host, link)
    same = [n for n in names if link_host and endpoint_host(host, n) == link_host]
    if len(same) == 1:
        return same[0]
    if len(names) == 1:
        return names[0]
    if refused is not None:
        raise refused
    return ""


def conf_endpoint(conf: Conf | None) -> tuple[str, int]:
    """(хост, порт) строки `Endpoint` пира конфига; нет или не разобрать — ("", 0)."""
    if conf is None:
        return "", 0
    for line in conf.lines:
        if line.section == "Peer" and line.key.lower() == "endpoint":
            return srvaddr.split(line.value)
    return "", 0


def uplink_conf(host: Host) -> Conf | None:
    try:
        return host.gw_link_get("uplink")
    except HostRefused:
        return None


def link(host: Host, name: str, clock: Clock, max_age: int, month: tuple[str, int, int]) -> Link:
    """Линк по `iface.show` одним вопросом (рукопожатия и счётчики в нём же), свой адрес — `iface.live_addrs`."""
    now = clock.now().timestamp()
    at = clock.moment()
    mon, mrx, mtx = month
    try:
        peers = host.show(name)
    except HostRefused as e:
        hs: Handshake = "absent" if e.refusal.code == "failed" else "unknown"
        return Link(up=False, alive=False, handshake=hs, age=None, rx=Bytes(0), tx=Bytes(0), addr=None, peer=None,
                    month=mon, month_rx=Bytes(mrx), month_tx=Bytes(mtx), at=at)
    ts = max((int(p.handshake or 0) for p in peers), default=0)
    age = Seconds(max(0, int(now - ts))) if ts else None
    hs = "never" if age is None else ("fresh" if age <= max_age else "stale")
    try:
        addrs = host.live_addrs(name)
    except HostRefused:
        addrs = ()
    peer: Addr4 | None = None
    if len(peers) == 1:
        got = srvaddr.fresh_host(peers[0].endpoint, peers[0].handshake, now)
        peer = Addr4(got) if got else None
    return Link(up=True, alive=age is not None and age <= max_age, handshake=hs, age=age,
                rx=Bytes(sum(int(p.rx) for p in peers)), tx=Bytes(sum(int(p.tx) for p in peers)),
                addr=IfAddr4(addrs[0]) if addrs else None, peer=peer, month=mon, month_rx=Bytes(mrx),
                month_tx=Bytes(mtx), at=at)


def handshake(host: Host, iface: str, clock: Clock, fresh_s: int) -> tuple[Handshake, Seconds | None]:
    try:
        got = host.handshake(iface)
    except HostRefused:
        return "unknown", None
    if not got.present:
        return "absent", None
    if got.at is None:
        return "never", None
    age = Seconds(max(0, int(clock.now().timestamp()) - int(got.at)))
    return ("fresh" if age <= fresh_s else "stale"), age


def uplink(host: Host, iface: str, clock: Clock) -> Uplink:
    """Аплинк: рукопожатие (свежее — не старше `UPLINK_STALE_S`), хост Endpoint из его конфига, отпечаток
    открытого ключа устройства, политика «Telegram → аплинк» (`None` — не узнать)."""
    if not iface:
        return Uplink(iface=None, handshake="absent", age=None, endpoint="", endpoint_is_ip=False, device="",
                      rule=None, route=None)
    hs, age = handshake(host, iface, clock, UPLINK_STALE_S)
    ep, _port = conf_endpoint(uplink_conf(host))
    try:
        device = str(host.params(iface).pub)[:8]
    except HostRefused:
        device = ""
    rule: bool | None
    route: bool | None
    try:
        pol = host.gw_policy(UPLINK_TABLE, TG_MARK, iface)
        rule, route = bool(pol.rule), bool(pol.route)
    except HostRefused:
        rule = route = None
    return Uplink(iface=IfName(iface), handshake=hs, age=age, endpoint=token(ep), endpoint_is_ip=nets.is_ip(ep),
                  device=device, rule=rule, route=route)


__all__ = ["CHAINS", "LINK_IF", "LinkFacts", "RSV_IF", "TG_MARK", "UNREAD", "UPLINK_TABLE", "conf_endpoint",
           "endpoint_host", "enabled_of", "env", "forced", "handshake", "lan_nets", "link", "link_facts", "link_if",
           "moment_of", "plumbing", "set_items", "state", "table", "table_of", "token", "unit", "unit_state",
           "uplink", "uplink_conf", "uplink_if", "uplink_if_strict", "uplink_named"]
