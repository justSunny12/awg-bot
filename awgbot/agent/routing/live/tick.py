"""tick.py — такт `routing.liveness`: зонды → окно и серии → решение под замком переключения → рубильник →
слова.

Зонды — СНАРУЖИ замка и транзакции: они длятся секунды (сеть), и держать на это время базу или перестройку
значило бы менять один отказ на другой. Рука переключила, пока шли зонды, — решение по прежнему несущему
устарело: этим тактом автомат не переключает, решение, рубильник и слова — по несущему после зондов.
Политика слотов (таблицы и правила слотов, правило метки, маршрут таблицы доступа, подрезка MSS) — на
первом такте до зондов (без правила по метке зонд запасного ушёл бы основной таблицей и «прошёл» бы за
мёртвый линк), при смене вердикта и каждый 10-й такт; правило линка пары (РФ-доступ через второй сервер:
адрес второй стороны — порт `Spare.pair`) — тем же ритмом и сразу, как пара сменилась.

Рубильник — переходы маркировки по подсетям пользователей (основной и окна переезда — оба). Частично
поставленные переходы — «не поставлен». Включение ставит только то, без чего метка никуда не ведёт: правило
метки и — если маршрута таблицы доступа нет вовсе — маршрут в линк несущего; стоящий маршрут не трогается.
"""
from __future__ import annotations

import logging
from functools import partial
from typing import Callable, Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import engine
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import probes
from awgbot.agent.routing.live.announce import announce
from awgbot.agent.routing.live.decide import Round, decide
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.store import ACTIVE, LINK_OK
from awgbot.core.route.model import PolicyResult
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.routing")

POLICY_EVERY: Final = 10                 # страховочная постановка политики слотов — каждый N-й такт


def _step(what: str, fn: Callable[[], PolicyResult | bool]) -> None:
    try:
        got = fn()
    except HostRefused as e:
        log.warning("routing: %s: %s", what, e)
        return
    if isinstance(got, PolicyResult):
        act_mod.missed(what, got)


def policy(c: Core, found: list[Cand], act: Cand | None) -> None:
    """Статическая часть политики, идемпотентно: маршрут таблицы доступа — в линк несущего, таблица и правило
    каждого слота выбора, подрезка MSS на его линке, правило метки. Отказ одного шага остальные не ждут."""
    table = c.table()
    if act is not None:
        _step("маршрут таблицы доступа", lambda: c.host.active_put(table, act.link))
    for g in found:
        _step(f"политика слота {g.slot}", partial(c.host.slot_put, table, g.slot, g.link, g.via))
        _step(f"подрезка MSS на {g.link}", partial(c.host.clamp_add, g.link))
    _step("правило метки", lambda: c.host.rule_put(table, c.fwmark()))


def rfpeer(c: Core, *, force: bool) -> None:
    pair = c.spare.get().pair()
    want = None if pair is None else str(pair.peer4)
    done, had = c.mem.rfpeer
    if not force and done and had == want:
        return
    try:
        act_mod.missed("правило линка пары", c.host.rfpeer_put(c.table(), want))
        c.mem.rfpeer = (True, want)
    except HostRefused as e:
        log.warning("routing: правило линка пары: %s", e)


def marking(c: Core, on: bool, act: Cand | None) -> None:
    """Рубильник; отказ службы хоста — `HostRefused`."""
    if not on:
        if c.host.hooks_put(()):
            log.info("routing: маркировка снята")
        return
    subnets = [str(i.subnet) for i in c.peers.ifaces()]
    if subnets and set(subnets) <= {str(h) for h in c.host.state().hooks}:
        return
    act_mod.missed("правило метки", c.host.rule_put(c.table(), c.fwmark()))
    if c.host.policy_state().route is None and act is not None:
        act_mod.missed("маршрут таблицы доступа", c.host.active_put(c.table(), act.link))
    c.host.hooks_put(subnets)
    log.info("routing: маркировка включена (%d подсет.)", len(subnets))


def tick(c: Core) -> Moment | None:
    if not engine.available(c):
        return None
    engaged = c.on()
    rows = c.slots.list()
    found = act_mod.cands(c, rows)
    act = act_mod.active(c, found)
    raw_active = c.store.get(ACTIVE)
    first = c.mem.tick is None
    if engaged and found and first:
        policy(c, found, act)
    results = probes.all_slots(c, found, act) if engaged and found else {}
    c.mem.verdicts = dict(results)
    verdict = results.get(act.slot, "down") if (engaged and act is not None) else "down"
    c.mem.tick = (-1 if c.mem.tick is None else c.mem.tick) + 1
    last, c.mem.last_verdict = c.mem.last_verdict, verdict           # до вызова: отказ не повторяется каждый такт
    beat = c.mem.tick % POLICY_EVERY == 0
    if engaged and found and not first and (verdict != last or beat):
        policy(c, found, act)
    if engaged:
        rfpeer(c, force=first or beat)
    was_on = c.store.get(LINK_OK) == "1"
    with c.switch:
        raw_now = c.store.get(ACTIVE)
        hand_moved = raw_now != raw_active
        if hand_moved:
            log.info("routing: несущий слот сменили рукой во время замера — автомат этим тактом не переключает")
            raw_active = raw_now
            act = act_mod.active(c, found)
            verdict = results.get(act.slot, "down") if (engaged and act is not None) else "down"
        # несущий трафик: записанный, а не записан — по прошлому такту (ключ пишут переключения, не каждый такт)
        held = raw_active or ("" if c.mem.carried is None else str(c.mem.carried))
        carried = next((int(s.id) for s in rows if str(s.id) == held and not s.usable), None)
        r = Round(found=found, results=results, act=act, prev=act, verdict=verdict, line=carried)
        if carried is None and not found and rows:
            r.line = next((int(s.id) for s in rows if not s.usable), None)
        decide(c, r, engaged=engaged, was_on=was_on, hand_moved=hand_moved)
        if r.switched_to is not None:
            try:
                act_mod.missed("переключение", c.host.active_put(c.table(), r.switched_to.link))
            except HostRefused as e:
                log.warning("routing: переключение на слот %s не удалось: %s", r.switched_to.slot, e)
    try:
        with c.mutation:
            marking(c, r.ok, r.act)
    except HostRefused as e:
        log.warning("routing: рубильник маркировки: %s", e)
        return None
    c.store.put(LINK_OK, "1" if r.ok else "0")
    if r.act is not None and r.line is None:
        c.mem.carried = r.act.slot
    if engaged:
        announce(c, r, raw_active, rows)
    return None


__all__ = ["marking", "policy", "rfpeer", "tick"]
