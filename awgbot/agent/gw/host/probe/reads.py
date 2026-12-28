"""reads.py — что агент видит на хосте шлюза: линк, аплинк, таблица — по одному чтению службы хоста; юнит
обвязки читает замок (`lock.Reasserter.unit`).

Каждое чтение отдаёт значение, а не бросает: панель обязана рисоваться и на полумёртвом шлюзе. Отказ службы
хоста — «не узнать» (`None`, `unknown`), а не отрицательный факт; исключение — `iface.show` линка: интерфейса в
ядре нет (`failed`) — это и есть «линк лежит», как монитор считал всегда.
"""
from __future__ import annotations

from datetime import datetime
from typing import Final, Literal, Sequence

from awgbot.agent.gw.host._host import Ifaces, Rig, Routes
from awgbot.agent.gw.host.model import (UPLINK_STALE_S, Handshake, Link, LinkPeer, NamedSet, Plumbing, SshPort,
                                        StateTold, Table, UnitState, Uplink)
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import prints, wgconf
from awgbot.agent.wire.gwchan.doc import UplinkConf
from awgbot.common import nets, srvaddr
from awgbot.core.fw.model import GwTable
from awgbot.core.iface.model import PeerSeen, PeerState
from awgbot.core.link.model import Conf, GwEnv, GwState
from awgbot.core.route.model import DefaultRoute
from awgbot.core.unit.model import ENABLED
from awgbot.core.unit.model import UnitState as CoreUnit
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Addr4, Bytes, IfAddr4, IfName, Moment, Net4, Port, Seconds, WgKey

LINK_IF: Final = "awglink"             # интерфейс линка, пока юнит обвязки его не назвал (как у скрипта обвязки)
RSV_IF: Final = "awgrsv"               # линк к резерву: аплинком не бывает
UPLINK_TABLE: Final = 100              # политика «Telegram → аплинк»: таблица и метка — как у скрипта обвязки
TG_MARK: Final = 1
TOKEN_MAX: Final = 64
Found = Literal["named", "script", "server", "only", "fresh", "unread", ""]   # как найден аплинк
CHAINS: Final = ("input", "tunnel_in", "forward", "postrouting", "output")   # цепочки таблицы `awg_gw_guard`


def token(value: object) -> str:
    return str(value)[:TOKEN_MAX]


def moment_of(clock: Clock, epoch: int) -> Moment:
    return clock.moment(datetime.fromtimestamp(int(epoch), tz=STORE_TZ))


# ── юнит и параметры обвязки ─────────────────────────────────────────────────
def state(host: Rig) -> GwState | None:
    try:
        return host.gw_state()
    except HostRefused:
        return None


def env(host: Rig) -> GwEnv | None:
    try:
        return host.gw_env()
    except HostRefused:
        return None


def link_if(gw_env: GwEnv | None) -> str:
    return str(gw_env.link_if) if gw_env is not None and gw_env.link_if else LINK_IF


def enabled_of(got: CoreUnit) -> bool:
    """Как код 0 у `systemctl is-enabled`: включён, в том числе статически или через другой юнит."""
    return got.file_state in ENABLED


LinkFacts = tuple[str | None, str | None, str | None]     # (штамп договора, отпечаток раздела `link`, хост Endpoint)
UNREAD: Final[LinkFacts] = (None, None, None)
POLICY_KEYS: Final = ("PostUp", "PostDown")   # строки политики аплинка дописывает скрипт обвязки, сервер их не шлёт


def told(st: GwState | None) -> StateTold:
    """Что о себе сказал скрипт обвязки (`gateway.status`); не прочитано — «не узнать»."""
    if st is None:
        return StateTold("unknown", None, None, False, None, None, None, None)
    return StateTold(mark=st.mark if st.applied else "unknown", lan_addr=st.lan_addr, router=st.router,
                     installed=bool(st.installed), lan_if=IfName(str(st.lan_if)) if st.lan_if else None,
                     lan_fail=str(st.lan_fail), lan_holder=str(st.lan_holder), lan_holder_addr=st.lan_holder_addr)


def told_now(host: Rig) -> StateTold | None:
    """То же чтением сейчас; служба хоста не ответила — `None`."""
    st = state(host)
    return None if st is None else told(st)


def plumbing(st: GwState | None, unit_now: UnitState, enabled: bool | None, *,
             lan: tuple[tuple[Net4, ...] | None, tuple[str, ...] | None] = (None, None),
             link: LinkFacts = UNREAD, uplink_print: str | None = None) -> Plumbing:
    lan4, lan6 = lan
    contract_, print_, host_ = link
    return Plumbing(unit=unit_now, enabled=enabled, **told(st)._asdict(), lan_nets=lan4, lan_nets6=lan6, contract=contract_, link_print=print_, link_host=host_,
                    uplink_print=uplink_print)


# ── подсети интерфейса маршрута по умолчанию, штамп договора линка ──────────
def lan_nets(host: Routes, route: DefaultRoute | None) -> tuple[tuple[Net4, ...] | None, tuple[str, ...] | None]:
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


def link_facts(host: Rig) -> LinkFacts:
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
def table(host: Routes) -> tuple[Table | None, bool]:
    """Таблица `awg_gw_guard` одним чтением: (таблица или `None`, не прочиталась ли)."""
    try:
        got = host.gw_table()
    except HostRefused:
        return None, True
    return (table_of(got) if got.present else None), False


# таблицы нет: прочитано, и её нет (не «не прочиталась»)
NO_TABLE: Final = Table(present=False, chains=(), sets=(), masq_ifaces=(), router_masq=(), ssh_ports=(),
                        ssh_filter=False)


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
def endpoint_host(host: Ifaces, iface: str) -> str:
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


def uplink_found(host: Ifaces, st: GwState | None, link: str, named: str = "") -> tuple[str, Found]:
    """Туннель-аплинк к серверу и как он найден: заданный настройкой (`named`); иначе тот, что решил скрипт обвязки
    при применении (`script`: скрипт узнаёт аплинк по ключу признания); иначе интерфейс AWG с тем же хостом второй
    стороны, что у линка (`server`: тот же сервер); иначе единственный не-линк (`only`: догадка — ключей она не
    сверяет). Не нашли — ("", ""); интерфейсы ядра не прочитаны — ("", "unread"): «не узнать» — не «нет».
    `fresh` — имя по умолчанию первого аплинка, его ставит транзакция, не поиск."""
    if named:
        return named, "named"
    if st is not None and st.uplink_if:
        return str(st.uplink_if), "script"
    try:
        names = [str(n) for n in host.names() if str(n) not in (link, RSV_IF)]
    except HostRefused:
        return "", "unread"
    link_host = endpoint_host(host, link)
    same = [n for n in names if link_host and endpoint_host(host, n) == link_host]
    if len(same) == 1:
        return same[0], "server"
    if len(names) == 1:
        return names[0], "only"
    return "", ""


def uplink_if(host: Ifaces, st: GwState | None, link: str, named: str = "") -> str:
    """Туннель-аплинк к серверу (`uplink_found` без того, как найден); не нашли — пусто."""
    return uplink_found(host, st, link, named)[0]


def conf_endpoint(conf: Conf | None) -> tuple[str, int]:
    """(хост, порт) строки `Endpoint` пира конфига; нет или не разобрать — ("", 0)."""
    if conf is None:
        return "", 0
    for line in conf.lines:
        if line.section == "Peer" and line.key.lower() == "endpoint":
            return srvaddr.split(line.value)
    return "", 0


def uplink_conf(host: Rig) -> Conf | None:
    try:
        return host.gw_link_get("uplink")
    except HostRefused:
        return None


def uplink_read(host: Rig) -> tuple[Conf | None, bool]:
    """Стоящий конфиг аплинка одним чтением: (конфиг или `None` — его нет, прочитан ли)."""
    try:
        return host.gw_link_get("uplink"), True
    except HostRefused:
        return None, False


def uplink_of(conf: Conf, pubkey: str, prev_pubkey: str) -> UplinkConf:
    """Стоящий аплинк в форме раздела документа: конфиг без строк политики и ключи признания."""
    text = wgconf.render(wgconf.drop_keys(wgconf.parse(wgconf.from_lines(conf)), POLICY_KEYS), "uplink", conf.stamp)
    return UplinkConf(conf=text, pubkey=pubkey, prev_pubkey=prev_pubkey)


def uplink_print_of(conf: Conf | None, pubkey: str, prev_pubkey: str) -> str:
    """Отпечаток раздела `uplink` тем же правилом, что у снимка: конфига нет — пусто. Одна функция и для обхода, и
    для транзакций, правящих факты: разойдись они в правиле — отпечаток дребезжал бы между транзакцией и тактом.
    Не разбирается (служба хоста отдала текст, который разбор документа не берёт, — длиннее его предела) — пусто, как
    у `prints.link_print`: иначе исключение уронило бы весь обход такта, а не один отпечаток."""
    if conf is None:
        return ""
    try:
        return prints.uplink_print(uplink_of(conf, pubkey, prev_pubkey))
    except wgconf.WgConfError:
        return ""


def uplink_print_seen(read: tuple[Conf | None, bool], env: GwEnv | None) -> str | None:
    """Отпечаток аплинка обхода: конфиг не прочитан — «не узнать»; конфига нет — пусто (ключи признания тогда ни при
    чём); строки юнита с ключами не прочитаны — «не узнать»."""
    conf, ok = read
    if not ok:
        return None
    if conf is None:
        return ""
    if env is None:
        return None
    return uplink_print_of(conf, str(env.gateway_pubkey or ""), str(env.gateway_prev_pubkey or ""))


def peer_of(peers: Sequence[PeerState], clock: Clock, max_age: int, now: float) -> LinkPeer | None:
    """Пир линка по ответу `iface.show` на момент `now`: пиров не один — `None`. «Жив» — тем же правилом, что
    `Link.alive`: рукопожатие было и его возраст в целых секундах не больше настройки модуля (дробный возраст на
    границе давал бы «линк жив, пир нет» в одном обходе)."""
    if len(peers) != 1:
        return None
    p = peers[0]
    host, port = srvaddr.split(p.endpoint)
    addr = srvaddr.unicast(host)
    ts = int(p.handshake or 0)
    alive = bool(ts) and 0 <= int(now) - ts <= max_age      # позже часов (их перевели назад) — возраст не узнать
    return LinkPeer(pub=WgKey(str(p.pub)), addr=Addr4(addr) if addr else None,
                    port=Port(port) if addr and port else None,
                    handshake=moment_of(clock, ts) if ts else None, alive=alive)


def link(host: Ifaces, name: str, clock: Clock, max_age: int,
         month: tuple[str, int, int]) -> tuple[Link, LinkPeer | None]:
    """Линк по `iface.show` одним вопросом (рукопожатия и счётчики в нём же), свой адрес — `iface.live_addrs`; пир
    линка — из того же ответа (соседям такта: второго `iface.show` у них нет). Отказ чтения — пира нет."""
    now = clock.now().timestamp()
    at = clock.moment()
    mon, mrx, mtx = month
    try:
        peers = host.show(name)
    except HostRefused as e:
        hs: Handshake = "absent" if e.refusal.code == "failed" else "unknown"
        return Link(up=False, alive=False, handshake=hs, rx=Bytes(0), tx=Bytes(0), addr=None, peer=None,
                    month=mon, month_rx=Bytes(mrx), month_tx=Bytes(mtx), at=at), None
    ts = max((int(p.handshake or 0) for p in peers), default=0)
    age = Seconds(max(0, int(now - ts))) if ts else None
    alive = age is not None and age <= max_age and ts <= int(now)     # позже часов — возраст не узнать, не «свежее»
    hs = "never" if age is None else ("fresh" if alive else "stale")
    unread = False
    try:
        addrs = host.live_addrs(name)
    except HostRefused:
        addrs, unread = (), True
    peer: Addr4 | None = None
    if len(peers) == 1:
        got = srvaddr.fresh_host(peers[0].endpoint, peers[0].handshake, now)
        peer = Addr4(got) if got else None
    return Link(up=True, alive=alive, handshake=hs,
                rx=Bytes(sum(int(p.rx) for p in peers)), tx=Bytes(sum(int(p.tx) for p in peers)),
                addr=IfAddr4(addrs[0]) if addrs else None, peer=peer, month=mon, month_rx=Bytes(mrx),
                month_tx=Bytes(mtx), at=at, handshake_at=moment_of(clock, ts) if ts else None,
                addr_unread=unread), \
        peer_of(peers, clock, max_age, now)


def handshake(host: Ifaces, iface: str, clock: Clock, fresh_s: int) -> tuple[Handshake, Seconds | None]:
    """Рукопожатие интерфейса и его возраст. Момент позже часов (часы перевели назад) — `stale` без возраста:
    настоящий возраст не узнать, и свежесть не доказана ни пробе, ни решению «аплинк мёртв»."""
    try:
        got = host.handshake(iface)
    except HostRefused:
        return "unknown", None
    return _aged(got.at, clock, fresh_s) if got.present else ("absent", None)


def _aged(at: int | None, clock: Clock, fresh_s: int) -> tuple[Handshake, Seconds | None]:
    if at is None:
        return "never", None
    now = int(clock.now().timestamp())
    if int(at) > now:
        return "stale", None
    age = Seconds(now - int(at))
    return ("fresh" if age <= fresh_s else "stale"), age


SeenAll = dict[str, tuple[PeerSeen, ...]]     # интерфейс → рукопожатия его пиров


def seen_all(host: Ifaces) -> SeenAll:
    """Рукопожатия всех интерфейсов одним чтением. Служба хоста не ответила — пусто: интерфейс, которого в ответе
    нет, спрашивают поимённо, «нет в перечне» само ничего не значит."""
    out: SeenAll = {}
    try:
        for p in host.handshakes():
            out[str(p.iface)] = (*out.get(str(p.iface), ()), p)
    except HostRefused:
        return {}
    return out


def handshake_seen(host: Ifaces, iface: str, seen: SeenAll, clock: Clock,
                   fresh_s: int) -> tuple[Handshake, Seconds | None]:
    """`handshake` по общему чтению `seen`; интерфейса в нём нет — своим вопросом."""
    if iface not in seen:
        return handshake(host, iface, clock, fresh_s)
    return _aged(max((int(p.at or 0) for p in seen[iface]), default=0) or None, clock, fresh_s)


def uplink(conf: Conf | None, routes: Routes, ifaces: Ifaces, iface: str, clock: Clock) -> Uplink:
    """Аплинк: рукопожатие (свежее — не старше `UPLINK_STALE_S`), хост Endpoint из его конфига (прочитан обходом
    один раз — `uplink_read`), отпечаток открытого ключа устройства, политика «Telegram → аплинк» (`None` — не
    узнать)."""
    if not iface:
        return Uplink(iface=None, handshake="absent", endpoint="", endpoint_is_ip=False, device="",
                      rule=None, route=None)
    hs, _age = handshake(ifaces, iface, clock, UPLINK_STALE_S)
    ep, _port = conf_endpoint(conf)
    try:
        device = str(ifaces.params(iface).pub)[:8]
    except HostRefused:
        device = ""
    rule: bool | None
    route: bool | None
    try:
        pol = routes.gw_policy(UPLINK_TABLE, TG_MARK, iface)
        rule, route = bool(pol.rule), bool(pol.route)
    except HostRefused:
        rule = route = None
    return Uplink(iface=IfName(iface), handshake=hs, endpoint=token(ep), endpoint_is_ip=nets.is_ip(ep),
                  device=device, rule=rule, route=route)


__all__ = ["CHAINS", "Found", "LINK_IF", "LinkFacts", "POLICY_KEYS", "RSV_IF", "SeenAll", "TG_MARK", "UNREAD",
           "UPLINK_TABLE",
           "conf_endpoint", "endpoint_host", "enabled_of", "env", "forced", "handshake", "handshake_seen", "lan_nets", "link",
           "link_facts", "link_if", "moment_of", "peer_of", "plumbing", "seen_all", "set_items", "state", "table", "table_of",
           "told", "told_now",
           "token", "uplink", "uplink_conf", "uplink_found", "uplink_if", "uplink_named", "uplink_of",
           "uplink_print_of", "uplink_print_seen", "uplink_read"]
