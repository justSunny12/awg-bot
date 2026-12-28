"""status.py — шаг такта монитора: VPN-транзит и проверки группы `lan`.

Апстрим резолвера — по его статистике (`dns.upstreams`), без запроса наружу: за такт росли отказы и не росли
успешные отправки — апстрим молчит; запросов не было вовсе (локальная сеть спит) — держим прошлый вердикт: ждать
ответа некому, а спрашивать ради проверки значит завести маячок. Счётчики заворота и DNS с роутера — разностью с
прошлым тактом: растут — роутер шлёт; не растут дольше `ROUTER_SILENT_S` — нет. Интерфейс локальной сети переехал
(OMV собрал мост — адрес теперь на нём, правила остались на старом имени), адрес шлюза в той же подсети сменился
(статика в OMV, новый адрес DHCP — правила и рецепт роутера остались на прежнем) и таблицу `awg_lan` снёс
посторонний — обвязка перевыставляется сама, не чаще раза в `gw.host.model.REASSERT_GAP_S`. Не прочиталось — проверка «не
проверено», а не «нет»: по «не узнать» ничего не перевыставляется; непрочитанный счётчик — `None`, а не ноль.

Резолвер — свой экземпляр (`awg-gw-dns.service`) с `bind-dynamic`: он жив и без адреса локальной сети и занимает
адрес, как только тот появится (поздний DHCP, мост OMV). Судим по факту привязки (`lan.resolver_bind`), а не по
одному «юнит запущен»: адрес мог занять чужой процесс между применениями, и тогда запущенный экземпляр наборы не
наполняет. Юнит не запущен — отказ; адрес шлюза держит свой экземпляр — работает; адрес шлюза или все адреса держит
чужой — отказ с его именем и адресом (тем же пояснением, что у отказа применения `lan_port53`); адрес стоит, а
своего на нём нет — отказ, кроме первых `RESOLVER_GRACE_S` секунд после запуска юнита: systemd считает его
запущенным раньше, чем dnsmasq займёт адреса, и это окно — ожидание; адреса шлюза на хосте нет — тоже ожидание (`ok=None`,
в счёт проблем не идёт). 127.0.0.1 судится так же, как адрес шлюза (правило `dns_bound` скрипта). Адрес шлюза — из итога обвязки, если он стоит на хосте, иначе адрес той же
подсети, который стоит (его займёт экземпляр, а обвязка перевыставится).

Сначала читай, потом пиши: все обращения к службе хоста и перевыставление — до своей короткой транзакции записи
(`seen`, `counters`) в конце шага.
"""
from __future__ import annotations

import ipaddress
import logging
from datetime import datetime, timedelta
from typing import Collection, Final, Sequence

from awgbot.agent.gw.host.model import Plumbing, Probe
from awgbot.agent.gw.lan import feeds
from awgbot.agent.gw.lan.ctx import Ctx
from awgbot.agent.gw.lan.model import ROUTER_SILENT_S, Seat, Transit
from awgbot.agent.gw.model import Check, CheckCode, Note
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.dns.model import RESOLVER_GRACE_S, Upstream
from awgbot.core.fw.model import GwLanTable
from awgbot.core.iface.model import LinkAddrs
from awgbot.core.lan.model import ListsState
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, Moment, Net4

log = logging.getLogger("awgbot.agent.gw.lan")

RESOLVER: Final = "awg-gw-dns.service"
CLOCK_STEP_S: Final = 60.0                          # расхождение часов хоста с монотонными за такт больше — шаг часов
ALL: Final = "0.0.0.0"                               # слушатель на всех адресах
LOOPBACK: Final = "127.0.0.1"                        # адрес, на котором резолвер спрашивают с самого шлюза
LAN_TABLE: Final = "awg_lan"
_NOT_LAN: Final = ("awg", "veth", "br-", "docker")   # интерфейсы, которые локальной сетью не бывают
_NOT_PLACED: Final = frozenset({"lan_no_subnet", "lan_no_addr"})     # скрипт остановился на подсети: ничего не ставил


def _check(code: CheckCode, ok: bool | None, note: Note | None = None, *, heal: bool = False) -> Check:
    return Check(code, ok, "lan", heal=heal, note=note)


def upstream(ctx: Ctx, stats: Sequence[Upstream]) -> bool | None:
    """Отвечает ли апстрим — по счётчикам резолвера; счётчиков нет — `None`."""
    if not stats:
        return None
    sent = sum(int(u.sent) for u in stats)
    failed = sum(int(u.failed) for u in stats)
    prev = ctx.upstream_prev
    ctx.upstream_prev = (sent, failed)
    if prev is None or sent < prev[0] or failed < prev[1]:
        # первый взгляд (или резолвер перезапустился) — по накопленному с его старта
        if sent == 0:
            if ctx.upstream_ok is None:
                ctx.upstream_ok = True
            return ctx.upstream_ok
        ctx.upstream_ok = failed < sent
        return ctx.upstream_ok
    d_sent, d_failed = sent - prev[0], failed - prev[1]
    if d_sent == 0 and d_failed == 0:
        return True if ctx.upstream_ok is None else ctx.upstream_ok
    ctx.upstream_ok = d_failed < d_sent or d_failed == 0
    return ctx.upstream_ok


def _links(ctx: Ctx) -> Sequence[LinkAddrs] | None:
    """Адреса интерфейсов хоста — одно чтение на такт; не прочитались — `None`."""
    try:
        return tuple(ctx.host.addrs())
    except HostRefused:
        return None


def _found(links: Sequence[LinkAddrs] | None, subnet: str) -> tuple[str, str] | None:
    """(интерфейс, адрес) первого адреса из подсети — тем же правилом, что у скрипта обвязки; нет или не
    прочиталось — `None`."""
    try:
        want = ipaddress.IPv4Network(subnet, strict=False)
    except ValueError:
        return None
    if links is None:
        return None
    for link in links:
        name = str(link.name)
        if name == "lo" or name.startswith(_NOT_LAN):
            continue
        for cidr in link.addrs:
            addr = str(cidr).split("/", 1)[0]
            try:
                if ipaddress.IPv4Address(addr) in want:
                    return name, addr
            except ValueError:
                continue
    return None


def seats(ctx: Ctx, first: Collection[Net4]) -> tuple[Seat, ...] | None:
    """Адреса хоста с их подсетями — на тех же интерфейсах, где адрес ищет скрипт обвязки; подсети `first` — раньше
    прочих. Не прочитались — `None`."""
    links = _links(ctx)
    if links is None:
        return None
    out: list[Seat] = []
    for link in links:
        if str(link.name) == "lo" or str(link.name).startswith(_NOT_LAN):
            continue
        for cidr in link.addrs:
            at = ipaddress.IPv4Interface(str(cidr))
            out.append(Seat(net=Net4(str(at.network)), addr=Addr4(str(at.ip))))
    ahead = {str(n) for n in first}
    return tuple(sorted(out, key=lambda s: str(s.net) not in ahead))


def _on_host(links: Sequence[LinkAddrs], addr: str) -> bool:
    return any(str(cidr).split("/", 1)[0] == addr for link in links for cidr in link.addrs)


def _heal(ctx: Ctx, what: str) -> None:
    try:
        got = ctx.gwhost.reassert("repair", True)
        log.warning("шлюз: %s — перевыставление обвязки: %s", what, got.state)
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: %s — перевыставление обвязки не прошло: %s", what, e)


def _resolver(ctx: Ctx, links: Sequence[LinkAddrs] | None, gw: str | None, named: str | None,
              moving: bool) -> tuple[bool | None, Note | None, bool]:
    """(вердикт, пояснение, запущен ли юнит) по привязке, тем же правилом, что `dns_bound` скрипта: 127.0.0.1 и адрес
    шлюза держит свой экземпляр. `gw` — адрес шлюза в локальной сети, который стоит на хосте (нет — `None`: ждём,
    экземпляр займёт его сам); `named` — что о локальной сети названо (адрес из итога или подсеть; ничего — держать
    нечего, кроме 127.0.0.1); `moving` — обвязка перевыставляется в этом такте (адрес только что сменился). Адрес,
    который не держит никто, пока юнит запущен меньше `RESOLVER_GRACE_S` секунд, — ожидание, а не отказ: dnsmasq ещё
    занимает адреса. Чужой держатель — отказ сразу; сколько юнит запущен, не узнать — льготы нет."""
    try:
        bind = ctx.host.resolver()
    except HostRefused:
        return None, Note("unread"), False
    if bind.active is None:
        return None, Note("unread"), False
    if not bind.active:
        return False, Note("down", names=(RESOLVER,)), False
    own = {str(a) for a in bind.own}
    fresh = bind.up_s is not None and bind.up_s < RESOLVER_GRACE_S

    def gap(addr: str) -> Note | None:
        """Чего не хватает на адресе: держит свой — ничего; чужой (на нём или на всех) — он; никто — адреса."""
        if addr in own or ALL in own:
            return None
        for other in bind.foreign:
            if str(other.addr) in (addr, ALL):
                return Note("failed", names=_port53(other.proc, str(other.addr)))
        return Note("missing", names=(addr,))

    why = gap(LOOPBACK)
    if why is not None and not (fresh and why.code == "missing"):
        return False, why, True
    # 127.0.0.1 в льготе ещё свободен — ждём, но чужого на адресе шлюза это не прячет
    wait = None if why is None else Note("pending", names=(LOOPBACK,))
    if not named:
        return (True, None, True) if wait is None else (None, wait, True)
    if links is None:
        return None, Note("unread"), True
    if gw is None:
        for other in bind.foreign:
            if str(other.addr) == ALL:          # займёт и адрес шлюза, когда тот появится
                return False, Note("failed", names=_port53(other.proc, ALL)), True
        return None, Note("pending", names=(named,)), True
    why = gap(gw)
    if why is None:
        return (True, None, True) if wait is None else (None, wait, True)
    if why.code == "missing" and (moving or fresh):
        return None, Note("pending", names=(gw,)), True
    return False, why, True


def _port53(proc: str | None, addr: str | None) -> tuple[str, ...]:
    """Пояснение «порт 53 занят чужим»: код, имя (не узнано — пусто) и адрес — те же, что у отказа применения."""
    return ("lan_port53", proc or "") + (() if addr is None else (addr,))


def _stepped(ctx: Ctx, now: datetime) -> timedelta:
    """На сколько часы хоста шагнули с прошлого такта против монотонных (синхронизация после загрузки): на столько
    сдвигаются записанные до шага моменты — иначе простой шлюза сошёл бы за молчание роутера."""
    base = now.timestamp() - ctx.monotonic()
    was, ctx.clock_base = ctx.clock_base, base
    step = 0.0 if was is None else base - was
    return timedelta(seconds=step) if abs(step) > CLOCK_STEP_S else timedelta(0)


def _counters(ctx: Ctx, table: GwLanTable) -> tuple[dict[str, object], list[Check]]:
    last = ctx.store.counters()
    now = ctx.clock.now()
    step = _stepped(ctx, now)
    cur = {"lan": int(table.lan_pkts), "dns": int(table.dns_pkts)}
    out: dict[str, object] = dict(last)
    checks: list[Check] = []
    code: CheckCode
    for key, code in (("lan", "lan_traffic"), ("dns", "lan_dns")):
        raw_prev = last.get(key)
        prev = raw_prev if isinstance(raw_prev, int) and not isinstance(raw_prev, bool) else -1
        at_raw = last.get(f"{key}_at")
        at = at_raw if isinstance(at_raw, str) else ""
        if at and step:
            try:
                at = str(ctx.clock.moment(ctx.clock.parse(at) + step))
            except ValueError:
                at = ""
        if prev < 0 or cur[key] != prev:              # первый такт / рост / сброс
            at = str(ctx.clock.moment(now))
            checks.append(_check(code, True) if prev >= 0 else _check(code, None, Note("first_tick")))
        else:
            try:
                quiet = now - ctx.clock.parse(at) if at else timedelta(0)
            except ValueError:
                quiet = timedelta(0)
            ok = quiet < timedelta(seconds=ROUTER_SILENT_S)
            checks.append(_check(code, ok, None if ok else Note("silent", since=Moment(at))))
        out[key] = cur[key]
        out[f"{key}_at"] = at
    return out, checks


def observe(ctx: Ctx, probe: Probe) -> tuple[Transit | None, tuple[Check, ...]]:
    # строки юнита — из обхода того же такта: не прочитаны — «не узнать», а не «VPN-транзит выключен»
    env = probe.env
    if env is None:
        log.warning("шлюз: строки юнита обвязки обходом такта не прочитаны")
        return ctx.store.seen(), (_check("transit", None, Note("unread")),)
    if not env.lan_mode:
        if ctx.store.seen() is not None:
            with ctx.store.tx():
                ctx.store.seen_put(None)
        return None, ()
    # итог прогона обвязки — из обхода того же такта (`gw.host.probe`): не прочитан — интерфейса нет (переезд не
    # сверяется) и причины нет (снесённую таблицу решает её собственное чтение)
    plumbing = probe.plumbing
    lan_if = str(plumbing.lan_if) if plumbing.lan_if else None
    lan_fail = str(plumbing.lan_fail or "")
    lan_addr = plumbing.lan_addr
    subnet = str(env.lan_subnets[0]) if env.lan_subnets else None
    checks: list[Check] = []
    try:
        ls: ListsState | None = ctx.host.lists_state()
    except HostRefused as e:
        log.warning("шлюз: итог списков не прочитан: %s", e)
        ls = None
    # помощника списков нет — фиды применить нечем, ни свои, ни из канала; смотрим каждым тактом, а не по памяти о
    # провале своей задачи: пропал при живом канале — видно сразу, вернули «🚑 Восстановить» — проверка снята сразу
    if ls is None:
        checks.append(_check("lists_script", None, Note("unread")))
    elif not ls.lists_helper:
        checks.append(_check("lists_script", False, Note("absent")))
    if lan_fail:
        checks.append(_check("transit", False, Note("failed", names=_fail_names(lan_fail, plumbing))))
    links = _links(ctx) if subnet or lan_addr else None
    addr = None if lan_addr is None else str(lan_addr)
    found = _found(links, subnet) if subnet else None
    if lan_fail in _NOT_PLACED and links is not None and not found:
        # скрипт остановился на подсети и дальше ничего не ставил: резолвер, списки и таблица не сломаны, их нет — причина
        # одна, её и говорим
        transit = Transit(iface=None, addr=None, subnet=None if subnet is None else Net4(subnet),
                          resolver=None if env.resolver is None else Addr4(str(env.resolver)), uplink=probe.uplink.iface,
                          domains=None, nets=None, updated_at=None, lan_pkts=None, at=ctx.clock.moment())
        with ctx.store.tx():
            ctx.store.seen_put(transit)
        return transit, (_check("transit", False, Note("failed", names=_fail_names(lan_fail, plumbing))),)
    held = links is not None and addr is not None and _on_host(links, addr)
    moving = False
    if found and lan_if and found[0] != lan_if:
        moving = True
        _heal(ctx, f"локальная сеть переехала {lan_if} → {found[0]}")
        checks.append(_check("transit", False, Note("moved", names=(lan_if, found[0])), heal=True))
    elif found and addr and not held:
        moving = True
        # адрес шлюза сменился в той же подсети: правила и рецепт роутера стоят на прежнем — как при переезде
        _heal(ctx, f"адрес шлюза в локальной сети сменился {addr} → {found[1]}")
        checks.append(_check("transit", False, Note("moved", names=(addr, found[1])), heal=True))
    gw = addr if held else found[1] if found else None
    active, why, running = _resolver(ctx, links, gw, addr or subnet, moving)
    checks.append(_check("resolver", active, why))
    if running:
        try:
            up = upstream(ctx, ctx.host.upstreams())
        except HostRefused:
            up = None
        resolver = str(env.resolver) if env.resolver else ""
        checks.append(_check("upstream", up, None if up else
                             Note("silent", names=(resolver,) if resolver else ()) if up is False
                             else Note("unread")))
    else:
        checks.append(_check("upstream", None, Note("down", names=(RESOLVER,)) if active is False
                             else Note("unread")))
    try:
        table: GwLanTable | None = ctx.host.lan_table()
    except HostRefused as e:
        log.warning("шлюз: таблица %s не прочитана: %s", LAN_TABLE, e)
        table = None
    table_ok = table is not None and table.present and "prerouting" in table.chains
    if table is None:
        checks.append(_check("lan_table", None, Note("unread")))
    elif not table_ok and not lan_fail:
        # таблицу снёс посторонний (служба nftables с flush ruleset, ручной nft) — вернёт юнит
        _heal(ctx, f"таблицы {LAN_TABLE} нет")
        checks.append(_check("lan_table", False, Note("absent", names=(LAN_TABLE,)), heal=True))
    else:
        checks.append(_check("lan_table", table_ok, None if table_ok else Note("failed", names=(lan_fail,))))
    domains: int | None = None
    nets: int | None = None
    updated: str | None = None
    if ls is None:
        checks.append(_check("lists", None, Note("unread")))
    else:
        domains, nets = int(ls.domains), int(ls.nets)
        updated = str(ls.updated_at) if ls.updated_at else None
        lists_ok = table_ok and (nets > 0 or domains > 0)
        checks.append(_check("lists", lists_ok, None if lists_ok else Note("missing")))
    counters: dict[str, object] | None = None
    if table is not None and table.present:
        counters, more = _counters(ctx, table)
        checks += more
    transit = Transit(iface=None if lan_if is None else IfName(lan_if),
                      addr=None if lan_addr is None else Addr4(str(lan_addr)),
                      subnet=None if subnet is None else Net4(subnet),
                      resolver=None if env.resolver is None else Addr4(str(env.resolver)),
                      uplink=probe.uplink.iface, domains=domains, nets=nets,
                      updated_at=_later(ctx, updated, feeds.confirmed(ctx)),
                      lan_pkts=int(table.lan_pkts) if table is not None else None, at=ctx.clock.moment())
    with ctx.store.tx():
        if counters is not None:
            ctx.store.counters_put(counters)
        ctx.store.seen_put(transit)
    return transit, tuple(checks)


def _fail_names(lan_fail: str, plumbing: Plumbing) -> tuple[str, ...]:
    """Код причины и, если порт 53 держит чужой, — его имя и адрес (что из них узнано): их видит администратор."""
    holder = str(plumbing.lan_holder or "")
    addr = plumbing.lan_holder_addr
    if lan_fail != "lan_port53" or (not holder and addr is None):
        return (lan_fail,)
    return _port53(holder, None if addr is None else str(addr))


def _later(ctx: Ctx, written: str | None, confirmed: str | None) -> Moment | None:
    """Дата «обновлено»: позднее из записи списков помощником и подтверждения сервера, что фиды шлюза совпадают с
    его свежей сверкой (иначе неизменные источники выглядели бы застывшим обновлением)."""
    if not confirmed:
        return None if written is None else Moment(written)
    if not written:
        return Moment(confirmed)
    try:
        return Moment(written if ctx.clock.parse(written) >= ctx.clock.parse(confirmed) else confirmed)
    except ValueError:
        return Moment(written)


__all__ = ["observe", "seats", "upstream"]
