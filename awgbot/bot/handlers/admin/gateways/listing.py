"""listing.py — корень «🛰 Шлюзы»: доступ через шлюзы на сервере и шлюзы строками. Раздел общего механизма настроек
(`bot/settings/section.py`): открыть и переключить умеют его обработчики, своих здесь нет.

Доступ целиком — по `routing.engine`: идёт развёртывание (принятое или после восстановления из копии) — «разворачиваю»,
без кнопки; не развёрнут — «🚀 Развернуть»; развёрнут, а линк обвязки не записан — ждёт перезапуска бота, если только
последнее развёртывание не кончилось отказом: тогда он не развёрнут, и кнопка снова есть. Самопроверку знает служба
хоста — чтение рядом с пачкой и недолго; она молчит — включён ли доступ, говорит его настройка, а работает ли — «не
узнать», не 🟢.

Шлюзы строками: несущий трафик первым, остальные — резерв в порядке замеров, за ними слоты вне выбора (шлюз другой линии
выпусков — без действий, со словами «обнови»). У слота с открытой заменой устройства строка говорит о ней, а не о
живости; новый шлюз в подключении — своей строкой без двери. «переключить» — у резерва, который на связи или ещё
проверяется. Рукой или автоматом было последнее переключение, договор не говорит — строка без «авто».
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Final

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import ENABLED, FAILOVER, NO_SLOTS, Active, Engine, Lists, SlotHealth
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Join, PeerNets, Slot
from awgbot.agent.slots.model import Link as SlotLink
from awgbot.bot import reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import listing as kb
from awgbot.bot.keyboards.gateways import terms
from awgbot.bot.settings import section, values
from awgbot.render.clock import Clock
from awgbot.render.gateways import listing as words
from awgbot.render.gateways.terms import LISTS, name
from awgbot.render.remarks import routing_layer
from awgbot.render.textfmt import rich

# у резерва в этих состояниях трафик можно переложить: он отвечает или ещё не мерился; в замене линк на ключах новой
# команды, и трафик через него не пойдёт
_SWITCHABLE: Final = frozenset({"ok", "check"})


@dataclass(frozen=True)
class Seen:
    """`engine` — `None`: служба хоста не ответила; `on` — настройка доступа, `auto` — автопереключения."""
    engine: Engine | None
    on: bool
    auto: bool
    slots: list[Slot]
    health: list[SlotHealth]
    active: Active
    joins: list[Join]
    links: list[SlotLink]
    lists: Lists
    peers: PeerNets


async def _seen(link: Link) -> Seen:
    routing, slots = link.of(routing_api.Api, "routing"), link.of(slots_api.Api, "slots")
    got, engine = await asyncio.gather(
        link.batch(values.call(link, ENABLED, FAILOVER), slots.list.call(), routing.slots.call(), routing.active.call(),
                   slots.joins.call(), slots.links.call(), routing.lists.call(), slots.peer_nets.call()),
        reads.tried(routing.engine(), common.SLOW_READ))
    v, rows, health, active, joins, links, lists, peers = reads.batch_ok(got, "")
    v = values.Values(v)
    return Seen(common.far(engine), v.on(ENABLED), v.on(FAILOVER), rows, health, active, joins, links, lists, peers)


def _fn(s: Seen) -> words.Fn:
    e = s.engine
    if e is None:
        return "on" if s.on else "off"
    if (e.deploy is not None and e.deploy.state == "running") or e.why == "provisioning":
        return "deploying"
    failed = e.deploy is not None and e.deploy.state == "failed"
    if not e.provisioned or (not e.awake and failed):
        return "unprov"
    if not e.awake:
        return "sleep"
    return "on" if e.enabled else "off"


def _working(s: Seen) -> str:
    e = s.engine
    if not s.slots:
        return words.NO_GATEWAY
    if e is None:
        return words.UNKNOWN
    if e.working:
        return words.WORKING
    if e.why == "selfcheck":
        return words.broken(routing_layer(str(e.layer or ""), str(e.net or "")))
    return words.broken(words.OTHER_LINES if e.why == NO_SLOTS else "")


def _state(slot: Slot, health: SlotHealth | None, join: Join | None) -> words.State:
    if join is not None and join.state == "waiting":
        return "join"
    if join is not None and join.state == "connected":
        return "join_code"
    if join is not None and join.state != "closing":
        return "join_link"
    if not slot.usable:
        return "line"
    if health is None or health.standing == "unknown":
        return "check"
    if health.standing == "alive":
        return "ok"
    return "noinet" if health.verdict == "path" else "down"


def _named(slot: Slot) -> str:
    return name(int(slot.id), str(slot.name), str(slot.label))


def _gateways(s: Seen, clock: Clock) -> list[tuple[str, str]]:
    """Шлюзы строками: несущий трафик, резерв по порядку замеров, слоты вне выбора."""
    named = {int(x.id): x for x in s.slots}
    health = {int(h.slot): h for h in s.health}
    pings = {int(ln.slot): int(ln.ping.ms) for ln in s.links if ln.ping is not None}
    joins = {int(j.slot): j for j in s.joins}
    carrying = None if s.active.slot is None else int(s.active.slot)
    order = list(dict.fromkeys([*([carrying] if carrying in named else []), *(n for n in health if n in named), *named]))
    rows = []
    for n in order:
        slot, join, h = named[n], joins.get(n), health.get(n)
        state = _state(slot, h, join)
        value = words.standing(n == carrying, state, ping=pings.get(n), bad_for=0 if h is None else int(h.bad_for),
                               until="" if join is None else clock.tg_dt(join.expires_at))
        if n != carrying and state in _SWITCHABLE:
            value = words.verb(value, kb.switch(n))
        rows.append((kb.card(n, _named(slot)), value))
    return rows


def _joining(s: Seen, clock: Clock) -> list[tuple[str, str]]:
    """Новые шлюзы в подключении: строки слота у них ещё нет."""
    named = {int(x.id) for x in s.slots}
    return [words.new_join(str(j.name), str(j.state), clock.tg_dt(j.expires_at)) for j in s.joins
            if int(j.slot) not in named]


def _lists(s: Seen, two: bool, clock: Clock) -> str:
    when = "" if s.lists.updated_at is None else clock.tg_r(s.lists.updated_at)
    rows = [(LISTS, words.lists_value(int(s.lists.count), when))]
    if two and s.active.switched_at is not None:
        rows.append((words.SWITCHED, clock.tg_dt(s.active.switched_at)))
    tail = ""
    if two and s.peers.state == "ok":
        named = {int(x.id): x for x in s.slots}
        for p in s.peers.slots:
            nets = [str(t) for t in p.twins]
            rest = len(nets) - words.PEERS_SHOWN
            shown = words.twins(nets[:words.PEERS_SHOWN], kb.more(rest) if rest > 0 else "")
            slot = named.get(int(p.slot))
            rows.append((words.peer_label(name(int(p.slot), "", "") if slot is None else _named(slot)), shown))
    elif two:
        tail = rich.para(words.PEERS_OFF if s.peers.state == "off" else words.PEERS_FEW)
    return rich.fold(words.lists_title(two, when), rich.facts(rows), tail)


def _parts(s: Seen, gateways: bool, clock: Clock) -> screens.Parts:
    fn, count = _fn(s), len(s.slots)
    on, two = fn == "on", count > 1
    blocks = [words.head(fn, _working(s))]
    if fn == "unprov":
        blocks.append(rich.para(words.DEPLOY_HINT))
    elif fn == "sleep":
        blocks.append(rich.para(words.ASLEEP_HINT))
    elif on and not count:
        blocks.append(rich.para(words.ABOUT))
    elif on and count == 1:
        blocks.append(words.alone(_named(s.slots[0])))
    elif on and not s.auto:
        blocks.append(rich.para(words.AUTO_OFF))
    rows = _gateways(s, clock) if on else []
    rows += _joining(s, clock) if fn in ("on", "off") else []
    if on and two:
        rows.append((words.AUTO, kb.failover(s.auto)))
    blocks.append(rich.facts(rows))
    if on and count:
        blocks.append(_lists(s, two, clock))
    if on and two:
        blocks.append(words.note(s.auto))
    blocks += [kb.deploy() if fn == "unprov" else "", kb.restart() if fn == "sleep" else "",
               kb.enable() if fn == "off" and count else ""]
    if fn in ("on", "off") and not count:
        blocks.append(kb.join(first=True))
    elif on and count == 1 and not _joining(s, clock):
        blocks.append(kb.join(first=False))
    if on:
        blocks.append(kb.access())
    return words.page(terms.path(gateways), *blocks), common.under(gateways, at_root=True)


async def _enable(link: Link, on: bool) -> None:
    await link.of(routing_api.Api, "routing").enabled_put(on)


section.declare(section.Section(
    terms.ROOT, terms.LIST_KIND, _seen, _parts, dated=True,
    toggles=(section.Toggle(ENABLED, words.RF, said=words.RF_SAID, put=_enable, refused={NO_SLOTS: words.NO_SLOTS}),
             section.Toggle(FAILOVER, words.AUTO))))
