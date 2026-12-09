"""status.py — шаг такта монитора: VPN-транзит и проверки группы `lan`.

Апстрим резолвера — по его статистике (`dns.upstreams`), без запроса наружу: за такт росли отказы и не росли
успешные отправки — апстрим молчит; запросов не было вовсе (локальная сеть спит) — держим прошлый вердикт: ждать
ответа некому, а спрашивать ради проверки значит завести маячок. Счётчики заворота и DNS с роутера — разностью с
прошлым тактом: растут — роутер шлёт; не растут дольше `ROUTER_SILENT_S` — нет. Интерфейс локальной сети переехал
(OMV собрал мост — адрес теперь на нём, правила остались на старом имени) и таблицу `awg_lan` снёс посторонний —
обвязка перевыставляется сама, не чаще раза в `gw.host.model.REASSERT_GAP_S`. Не прочиталось — проверка «не
проверено», а не «нет»: по «не узнать» ничего не перевыставляется; непрочитанный счётчик — `None`, а не ноль.

Сначала читай, потом пиши: все обращения к службе хоста и перевыставление — до своей короткой транзакции записи
(`seen`, `counters`) в конце шага.
"""
from __future__ import annotations

import ipaddress
import logging
from datetime import timedelta
from typing import Final, Sequence

from awgbot.agent.gw.host.model import Probe
from awgbot.agent.gw.lan import feeds
from awgbot.agent.gw.lan.ctx import Ctx
from awgbot.agent.gw.lan.model import ROUTER_SILENT_S, Transit
from awgbot.agent.gw.mon.model import Check, CheckCode, Note
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.dns.model import Upstream
from awgbot.core.fw.model import GwLanTable
from awgbot.core.lan.model import ListsState
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, Moment, Net4

log = logging.getLogger("awgbot.agent.gw.lan")

RESOLVER: Final = "dnsmasq"
LAN_TABLE: Final = "awg_lan"
_NOT_LAN: Final = ("awg", "veth", "br-", "docker")   # интерфейсы, которые локальной сетью не бывают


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


def _iface_for(ctx: Ctx, subnet: str) -> str | None:
    """Интерфейс с адресом из подсети — тем же правилом, что у скрипта обвязки; нет или не прочиталось — `None`."""
    try:
        want = ipaddress.IPv4Network(subnet, strict=False)
        links = ctx.host.addrs()
    except (ValueError, HostRefused):
        return None
    for link in links:
        name = str(link.name)
        if name == "lo" or name.startswith(_NOT_LAN):
            continue
        for cidr in link.addrs:
            try:
                if ipaddress.IPv4Address(str(cidr).split("/", 1)[0]) in want:
                    return name
            except ValueError:
                continue
    return None


def _heal(ctx: Ctx, what: str) -> None:
    try:
        got = ctx.gwhost.reassert("repair", True)
        log.warning("шлюз: %s — перевыставление обвязки: %s", what, got.state)
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: %s — перевыставление обвязки не прошло: %s", what, e)


def _resolver(ctx: Ctx) -> bool | None:
    try:
        active = ctx.host.resolver().active
    except HostRefused:
        return None
    return None if active == "" else active == "active"


def _counters(ctx: Ctx, table: GwLanTable) -> tuple[dict[str, object], list[Check]]:
    last = ctx.store.counters()
    now = ctx.clock.now()
    cur = {"lan": int(table.lan_pkts), "dns": int(table.dns_pkts)}
    out: dict[str, object] = dict(last)
    checks: list[Check] = []
    code: CheckCode
    for key, code in (("lan", "lan_traffic"), ("dns", "lan_dns")):
        raw_prev = last.get(key)
        prev = raw_prev if isinstance(raw_prev, int) and not isinstance(raw_prev, bool) else -1
        at_raw = last.get(f"{key}_at")
        at = at_raw if isinstance(at_raw, str) else ""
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
        checks.append(_check("transit", False, Note("failed", names=(lan_fail,))))
    if subnet and lan_if:
        live = _iface_for(ctx, subnet)
        if live and live != lan_if:
            _heal(ctx, f"локальная сеть переехала {lan_if} → {live}")
            checks.append(_check("transit", False, Note("moved", names=(lan_if, live)), heal=True))
    active = _resolver(ctx)
    checks.append(_check("resolver", active,
                         None if active else Note("down", names=(RESOLVER,)) if active is False else Note("unread")))
    if active:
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


__all__ = ["observe", "upstream"]
