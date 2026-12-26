"""tick.py — такт `routing.liveness`: зонды → окно и серии → решение под замком переключения → рубильник →
слова.

Зонды — СНАРУЖИ замка и транзакции: они длятся секунды (сеть), и держать на это время базу или перестройку
значило бы менять один отказ на другой. Рука переключила, пока шли зонды, — решение по прежнему несущему
устарело: этим тактом автомат не переключает, решение, рубильник и слова — по несущему после зондов.

Состав решения — на момент решения: под замком переключения, в транзакции записи такт читает слоты заново и
решает только по тем, чьи номер и поколение (момент заведения строки слота) он замерил; признаки слота
(в замене, пригодный) — свежие. Слот, снятый за время зондов, в решение не входит — ни строки,
ни ключа несущего о нём такт не пишет; появившийся — решается следующим тактом, со своими замерами. Сверка и
запись — одной транзакцией: между ними снятие слота не ляжет. Память слотов такт сверяет с составом в начале
(`window.claim`); вердикты такта (`Memory.verdicts`) — после решения, по тем же слотам. Слот, ставший в замене
устройства за время зондов, в решение входит без замера: замер — прежней установки.

Таблицы ушедших слотов: такт помнит номера, чьи таблицы числятся в образе службы хоста (`Memory.tables`; образ
читается один раз за жизнь процесса), и снимает те, которых нет среди всех строк состава, — отказ снятия
повторяется следующим тактом. Номера помнятся до чтения состава: таблица слота, рождённого после чтения, не
снимается по устаревшему составу. Самопроверка обвязки не прошла — сверка таблиц всё равно идёт (линк обвязки
задан), иначе снятый при сломанной обвязке слот оставил бы таблицу навсегда; линка обвязки нет — такт без чтений.
Маршрут таблицы доступа при пустом составе: строк слотов нет — маршрут прочь из образа службы хоста (`unroute`), иначе
образ вёл бы его в линк ушедшего шлюза, и служба хоста каждым своим тактом ставила бы его заново. Один вызов на
пустой состав (`Memory.route_off`); любая постановка маршрута в линк снова его взводит. Отказ снятия повторяется
каждым тактом, а строкой журнала — один раз на тот же отказ (`Memory.route_told`): стойкий отказ (таблица сменена
без перезапуска) иначе писал бы строку каждую минуту; другой отказ — новая строка, удачное снятие и новая
постановка маршрута в линк (`Memory.routed`) память сбрасывают.
Политика слотов (таблицы и правила слотов, правило метки, маршрут таблицы доступа, подрезка MSS) — на
первом такте до зондов (без правила по метке зонд резервного слота ушёл бы основной таблицей и «прошёл» бы за
мёртвый линк), при смене вердикта и каждый 10-й такт.

Долг маршрута: маршрут таблицы доступа в линк несущего ставит одна функция `route` — из политики, после выбора
или переключения такта и на холодном старте. Не встал (отказ службы хоста или часть образа не встала) — зонд
несущего пошёл бы мимо его линка, и неудача легла бы в окно и в кэш улик как отказ шлюза: ложное
переключение. Поэтому долг помнится (`Memory.unrouted`), и следующий такт отдаёт его до зондов одним вызовом;
отдан — улики несущего забываются: замеры без маршрута — не про шлюз.

Рубильник — переходы маркировки по подсетям пользователей (основной и окна переезда — оба). Частично
поставленные переходы — «не поставлен». Включение ставит только то, без чего метка никуда не ведёт: правило
метки и — если маршрута таблицы доступа нет вовсе — маршрут в линк несущего; стоящий маршрут не трогается.
"""
from __future__ import annotations

import logging
from functools import partial
from typing import Any, Callable, Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import engine
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import probes, window
from awgbot.agent.routing.live.announce import announce, switched
from awgbot.agent.routing.live.decide import Round, decide
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.store import ACTIVE, LINK_OK
from awgbot.agent.slots.model import Slot
from awgbot.core.route.model import PolicyResult
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.routing")

POLICY_EVERY: Final = 10                 # страховочная постановка политики слотов — каждый N-й такт


def _step(what: str, fn: Callable[[], PolicyResult | bool]) -> bool:
    """Шаг политики; встал целиком — `True`."""
    try:
        got = fn()
    except HostRefused as e:
        log.warning("routing: %s: %s", what, e)
        return False
    if isinstance(got, PolicyResult):
        act_mod.missed(what, got)
        return not got.missed
    return True


def route(c: Core, what: str, cand: Cand) -> bool:
    """Маршрут таблицы доступа — в линк несущего; встал — `True`, не встал — долг маршрута до следующего такта."""
    c.mem.routed()
    ok = _step(what, lambda: c.host.active_put(c.table(), cand.link))
    c.mem.unrouted = not ok
    return ok


def policy(c: Core, found: list[Cand], act: Cand | None) -> None:
    """Статическая часть политики, идемпотентно: маршрут таблицы доступа — в линк несущего, таблица и правило
    каждого слота выбора, подрезка MSS на его линке, правило метки. Отказ одного шага остальные не ждут."""
    table = c.table()
    if act is not None:
        route(c, "маршрут таблицы доступа", act)
    for g in found:
        _step(f"политика слота {g.slot}", partial(c.host.slot_put, table, g.slot, g.link, None))
        _step(f"подрезка MSS на {g.link}", partial(c.host.clamp_add, g.link))
    _step("правило метки", lambda: c.host.rule_put(table, c.fwmark()))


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
        c.mem.routed()
        act_mod.missed("маршрут таблицы доступа", c.host.active_put(c.table(), act.link))
    c.host.hooks_put(subnets)
    log.info("routing: маркировка включена (%d подсет.)", len(subnets))


def held(c: Core) -> set[int] | None:
    """Номера таблиц слотов в образе — копия памяти; образ ещё не читан — читается сейчас, отказ — `None` (не
    узнали — снимать нечего, следующий такт спросит снова)."""
    if c.mem.tables is None:
        # множество — до чтения: постановка таблицы слота за время чтения дописывает номер в него, а не в пустоту
        c.mem.tables = seen = set()
        try:
            seen |= {int(s.slot) for s in c.host.policy_state().slots}
        except HostRefused as e:
            log.warning("routing: образ политики слотов не прочитан: %s", e)
            c.mem.tables = None
            return None
    return set(c.mem.tables)


def tables(c: Core, rows: list[Slot], known: set[int] | None) -> None:
    """Таблицы номеров, которых нет среди строк состава, — прочь; номера состава — в память."""
    if known is None or c.mem.tables is None:
        return
    have = {int(s.id) for s in rows}
    for n in sorted(known - have):
        # номер — прочь до вызова: постановка той же таблицы, легшая за время снятия, вписывает его снова, и
        # следующий такт снимает её повторно; при любом порядке с постановкой номер остаётся в памяти
        c.mem.tables.discard(n)
        try:
            got = c.host.slot_drop(c.table(), n)
        except HostRefused as e:
            log.warning("routing: таблица ушедшего слота %s не снята: %s", n, e)
            c.mem.tables.add(n)
            continue
        act_mod.missed(f"снятие таблицы слота {n}", got)   # образ уже без слота — ядро доведёт служба хоста
    c.mem.tables |= have


def _new(c: Core, said: tuple[Any, ...]) -> bool:
    """Отказ снятия маршрута не тот, что сказан прошлым тактом, — его строка журнала; помнится сказанный."""
    told, c.mem.route_told = c.mem.route_told, said
    return told != said


def unroute(c: Core, rows: list[Slot]) -> None:
    """Строк состава нет — маршрут таблицы доступа прочь (`active_put(table, None)`). Снят — помнится до следующей
    постановки маршрута; отказ службы хоста или часть не снята — повтор следующим тактом. Под замком переключения
    и по составу, перечитанному под ним: перекладка рукой и уход слота пишут маршрут под тем же замком, и снятие не
    ляжет поверх маршрута слота, заведённого после чтения состава тактом."""
    if rows or c.mem.route_off:
        return
    with c.switch:
        if c.slots.list():
            return
        try:
            got = c.host.active_put(c.table(), None)
        except HostRefused as e:
            if _new(c, ("refused", e.refusal.code, e.refusal.why)):
                log.warning("routing: маршрут таблицы доступа без слотов не снят: %s", e)
            return
        c.mem.route_off = not got.missed
        if not got.missed:
            c.mem.route_told = None
        elif _new(c, tuple((m.part, m.slot, m.why) for m in got.missed)):
            act_mod.missed("снятие маршрута таблицы доступа", got)


def tick(c: Core) -> Moment | None:
    if not engine.available(c):
        if c.slots.base_link() is not None and (c.mem.tables is None or c.mem.tables or not c.mem.route_off):
            known = held(c)
            rows = c.slots.list()
            tables(c, rows, known)
            unroute(c, rows)
        return None
    engaged = c.on()
    known = held(c)
    rows = c.slots.list()
    tables(c, rows, known)
    unroute(c, rows)
    window.claim(c, rows)
    found = act_mod.cands(c, rows)
    act = act_mod.active(c, found)
    raw_active = c.store.get(ACTIVE)
    first = c.mem.tick is None
    if engaged and found and first:
        policy(c, found, act)
    elif act is not None and c.mem.unrouted and route(c, "маршрут таблицы доступа", act):
        act_mod.forget(c, act.slot)
    results = probes.all_slots(c, found, act) if engaged and found else {}
    verdict = results.get(act.slot, "down") if (engaged and act is not None) else "down"
    c.mem.tick = (-1 if c.mem.tick is None else c.mem.tick) + 1
    last, c.mem.last_verdict = c.mem.last_verdict, verdict           # до вызова: отказ не повторяется каждый такт
    beat = c.mem.tick % POLICY_EVERY == 0
    if engaged and found and not first and (verdict != last or beat):
        policy(c, found, act)
    was_on = engine.passing(c)
    with c.switch:
        with c.store.tx(immediate=True):
            rows = c.slots.list()
            found = act_mod.same(found, rows)
            # замена началась, пока шли зонды: замер — прежней установки
            results = {g.slot: results[g.slot] for g in found if g.slot in results and not g.replacing}
            raw_now = c.store.get(ACTIVE)
            hand_moved = raw_now != raw_active
            if hand_moved:
                log.info("routing: несущий слот сменили рукой во время замера — автомат этим тактом не переключает")
                raw_active = raw_now
            act = act_mod.active(c, found)
            verdict = results.get(act.slot, "down") if (engaged and act is not None) else "down"
            # несущий — записанный ключ: его пишут холодный старт, выбор такта и переключения
            carried = act_mod.foreign(raw_active, rows)
            r = Round(found=found, results=results, act=act, prev=act, verdict=verdict, line=carried)
            if carried is None and not found and rows:
                r.line = next((int(s.id) for s in rows if not s.usable), None)
            decide(c, r, engaged=engaged, was_on=was_on, hand_moved=hand_moved)
            switched(c, r, rows)
        c.mem.verdicts = dict(results)
        if r.switched_to is not None:
            route(c, f"переключение на слот {r.switched_to.slot}", r.switched_to)
        elif r.chosen is not None and route(c, f"выбор несущего, слот {r.chosen.slot}", r.chosen):
            log.info("routing: несущего не было — трафик через слот %s (%s)", r.chosen.slot, r.chosen.link)
    try:
        with c.mutation:
            marking(c, r.ok, r.act)
    except HostRefused as e:
        log.warning("routing: рубильник маркировки: %s", e)
        return None
    c.store.put(LINK_OK, "1" if r.ok else "0")
    if engaged:
        announce(c, r, rows)
    return None


__all__ = ["held", "marking", "policy", "route", "tables", "tick", "unroute"]
