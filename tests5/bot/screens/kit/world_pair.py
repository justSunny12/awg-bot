"""Мир двух ролей: слот — только сопряжением, через агентов обеих сторон.

    async with pair(tmp_path, monkeypatch, sockdir) as p:
        await world_admin.base(p.server.world)
        await world_gw.admin(p.gateway.world)
        with p.sessions():
            slot = await join(p)                   # команда → терминал шлюза → код → смена ключей → документ

Бот шлюза подключается путём продукта: номер слота следующей команды (`slots.join_peek`), токен бота шлюза на
этот номер (`slots.join_bot_put`), команда с уже записанным токеном (`BotChoice(keep=True)`).

Команда подключения уходит на шлюз так же, как её вставил бы администратор в терминал: операцией `gw.join.begin`
от терминала хоста шлюза (класс клиента `cli`, правило `unclaimed`) — диспетчером агента шлюза с тем же журналом
действий. Код сверки шлюз показывает в ходе сопряжения (`gw.join.progress`), администратор сервера вводит его в
бота сервера (`slots.join_code`). Ожидание — событий сторон (фаза хода, состояние заявки), а не времени.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Awaitable, Callable, Sequence

from awgbot.agent import serve
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.channel.model import State
from awgbot.agent.gw.join.model import Progress
from awgbot.agent.gw.rekey.model import Rekey
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.routing.live.probes import HANDSHAKE_MAX_S
from awgbot.agent.routing.model import UP_STREAK
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import BotChoice, Issued, JoinVerdict
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates._net import Reply
from awgbot.proto.transport.inproc import InProc
from tools import agentcli

from .agent import Agent
from .pair import Pair, tick

WAIT_S = 10.0                          # предел провала: событие второй стороны так и не пришло
BEAT_S = 30                            # шаг часов между тактами живости (период зонда маршрутизации)


class Releases:
    """Выпуски на GitHub для сервера стенда (порт `net` сборки `updates`): список `tags` (пусто — ни одного
    выпуска; тогда шлюз ставится из набора своей версии). `asked` — адреса запросов по порядку."""

    def __init__(self, tags: tuple[str, ...] = ()) -> None:
        self.tags = tags
        self.asked: list[str] = []

    def get(self, url: str, accept: str) -> Reply:
        self.asked.append(url)
        assert "/releases?" in url, f"запрос к GitHub, которого стенд не знает: {url}"
        return Reply(body=json.dumps([{"tag_name": t, "draft": False, "prerelease": False, "assets": []}
                                      for t in self.tags]).encode())


def terminal(agent: Agent) -> join_api.Api:
    """`gw.join` от терминала хоста шлюза: диспетчер агента с классом клиента `cli` и журналом действий стенда."""
    found = serve.dispatcher(agent.rig.assembled, idem=DbIdem(agent.rig.kernel), log=agent.log)
    client = InProc(found, client="cli", part="cli", via=serve.PART)
    client.hello()
    keyed: Any = agentcli.Keyed(client, agent.path)          # тот же ключ на вызов, что у команды установщика
    api: join_api.Api = agentcli.of(join_api.Api, "gw.join", keyed)
    return api


async def until(what: str, probe: Callable[[], Any], limit: float = WAIT_S) -> Any:
    """Ждать, пока `probe()` не даст истинное (событие сторон в потоках сессий); не пришло — провал."""
    deadline = time.monotonic() + limit
    while True:
        got = probe()
        if got:
            return got
        if time.monotonic() > deadline:
            raise AssertionError(f"не дождались: {what}")
        await asyncio.sleep(0.01)


async def until_async(what: str, probe: Callable[[], Awaitable[Any]], limit: float = WAIT_S) -> Any:
    deadline = time.monotonic() + limit
    while True:
        got = await probe()
        if got:
            return got
        if time.monotonic() > deadline:
            raise AssertionError(f"не дождались: {what}")
        await asyncio.sleep(0.01)


async def issue(p: Pair, gateway: int = 0, device: int | None = None) -> Issued:
    """Команда подключения нового слота от администратора сервера с токеном бота шлюза `gateway` пары; `device` —
    устройство администратора, которым слот назовётся."""
    w = p.server.world
    await w.wire(w.admin, updates_api.Api, "updates", "check")
    slot = await w.wire(w.admin, slots_api.Api, "slots", "join_peek")
    await w.wire(w.admin, slots_api.Api, "slots", "join_bot_put", slot, p.gateways[gateway].bot.token, None)
    got: Issued = await w.wire(w.admin, slots_api.Api, "slots", "join_issue", "new", None, device,
                               BotChoice(token=None, keep=True))
    return got


async def code(p: Pair, gateway: int = 0, device: int | None = None) -> int:
    """Слот шлюза `gateway` пары сопряжением до принятого кода: строка слота у сервера, шлюз вышел из фазы
    сверки. Нужно `p.sessions()` (слушатель канала сервера и сессия шлюза). Ответ — номер слота. Провод линка
    кладётся между командой (сервер завёл линк слота) и её вводом на шлюзе (шлюз поднял линк по токену)."""
    links = p.server.agent.model.links.slots
    before = set(links)
    issued = await issue(p, gateway, device)
    (iface,) = set(links) - before
    p.wire(gateway, iface)
    term = terminal(p.gateways[gateway].agent)
    first: Progress = term.begin(issued.command)
    assert first.phase == "pairing", first
    shown: Progress = await until("код сверки на терминале шлюза", lambda: _code(term))
    w = p.server.world
    verdict: JoinVerdict = await w.wire(w.admin, slots_api.Api, "slots", "join_code", issued.join.slot,
                                        issued.join.id, shown.code)
    assert verdict.result == "ok", verdict
    await until("код принят на шлюзе", lambda: _phase(term) not in ("", "pairing"))
    return int(issued.join.slot)


async def join(p: Pair, gateway: int = 0, device: int | None = None) -> int:
    """Слот шлюза `gateway` пары сопряжением до конца: смена ключей линка закреплена обеими сторонами, первый
    документ применён, шлюз в фазе `done`, заявок у сервера нет, бот шлюза принят на положенном токене. Такты,
    которые в работе зовёт планировщик по просьбе сторон, зовёт мир — когда сторона дошла до места, где их
    просит. Нужно `p.sessions()`. Ответ — номер слота."""
    slot = await code(p, gateway, device)
    server, gw = p.server, p.gateways[gateway]
    slots = server.agent.api("slots")
    # `going` — `link_go` ушёл шлюзу, сторона сервера ещё на прежних ключах: здесь сервер просит такт переключения
    await until("сервер отдал шлюзу команду переключения ключей", lambda: slots.rekey_state(slot).stage == "going")
    await _tick(server, "slots.rekey_commit")
    rekey = gw.agent.api("gw.rekey")
    await until("шлюз закрепил новые ключи", lambda: _fixed(rekey.state()))
    await _tick(gw, "gw.join.finish")
    term = terminal(gw.agent)
    channel = gw.agent.api("gw.channel")
    await until("шлюз на постоянных ключах открыл обычную сессию",
                lambda: _phase(term) == "linked" and _open(channel.state()))
    # снимок шлюза: в работе замер монитора идёт при старте роли и по сроку, сессия отдаёт его серверу; документ
    # сервер собирает по снимку (без него слать нечего — неизвестно, что на шлюзе уже стоит)
    await _tick(gw, "gw.mon.tick")
    await _tick(gw, "gw.mon.push")
    await until("сопряжение на шлюзе дошло до конца", lambda: _phase(term) == "done")
    await until("заявок сопряжения у сервера нет", lambda: not slots.joins())
    await p.rebot(gateway)
    adapter = p.gateways[gateway].agent.api("channels.telegram")
    await until("бот шлюза принят на положенном токене", lambda: not adapter.adapter().waiting)
    await settled(p, gateway, slot)
    return slot


async def settled(p: Pair, gateway: int, slot: int, limit: float = WAIT_S) -> None:
    """Документ слота `slot` шлюза `gateway` применён и сервер это видит. Сервер досылает документ тактом
    доставки (новый слот меняет документы прежних: подсети соседей), шлюз применяет его в потоке сессии, а сервер
    узнаёт поколение шлюза только из снимка — снимок отстаёт до замера монитора. Мир зовёт такты, пока сервер не
    увидит документ применённым (событие сторон), а не ждёт сроков."""
    slots = p.server.agent.api("slots")
    gw = p.gateways[gateway]
    deadline = time.monotonic() + limit
    await _tick(p.server, "slots.deliver")
    while not _applied(slots.cfg(slot)):
        if time.monotonic() > deadline:
            raise AssertionError(f"не дождались: документ слота {slot} применён — {slots.cfg(slot)}")
        await _tick(gw, "gw.mon.tick")
        await _tick(gw, "gw.mon.push")
        await asyncio.sleep(0.01)


async def alive(p: Pair, ticks: int = UP_STREAK, *, step_s: int = BEAT_S, uplink: bool = False) -> None:
    """Слоты пары живы `ticks` тактов подряд: на каждом часы вперёд на `step_s`, провода всех шлюзов рукопожались
    в этот момент (`uplink` — и аплинки, иначе аплинк молчит со дня подключения), затем такты живости сервера —
    выбора маршрутизации (`routing.liveness`: зонды по политике модели хоста) и сессий слотов
    (`slots.liveness`: роль, сроки, мёртвые сессии). Серия `UP_STREAK` удачных — доступ «работает»."""
    for _ in range(ticks):
        p.clock.shift(seconds=step_s)
        for wires in p.wires.values():
            (wires.beat if uplink else wires.link.beat)(p.now())
        await _tick(p.server, "routing.liveness")
        await _tick(p.server, "slots.liveness")


async def fall(p: Pair, gateways: Sequence[int], ticks: int) -> None:
    """Линки шлюзов `gateways` пары перерезаны и `ticks` тактов живости не отвечают. Первый такт — когда последнее
    рукопожатие уже несвежее для зонда: резервный слот между редкими зондами судится свежестью рукопожатия и до
    этого момента остаётся «в порядке»; дальше — шагом `BEAT_S`. Прочие шлюзы бьются, как в `alive`."""
    for i in gateways:
        p.wires[i].link.cut()
    await alive(p, 1, step_s=HANDSHAKE_MAX_S + 1)
    await alive(p, ticks - 1)


def _applied(got: Any) -> bool:
    return got.gen_gateway == got.gen and not got.due and not got.failed


async def _tick(stand: Any, job: str) -> Any:
    """Такт в своём потоке, как у планировщика: такт, который спрашивает бота роли синхронным вызовом, из цикла
    событий стенда (там же живёт соединение бота) ждал бы сам себя."""
    return await asyncio.to_thread(tick, stand, job)


def _open(got: State) -> bool:
    return got.online and not got.joining


def _fixed(got: Rekey | None) -> bool:
    return got is not None and got.phase == "fixed"


def _code(term: join_api.Api) -> Progress | None:
    got = term.progress()
    return got if got is not None and got.code else None


def _phase(term: join_api.Api) -> str:
    got = term.progress()
    return "" if got is None else got.phase


__all__ = ["BEAT_S", "WAIT_S", "alive", "code", "fall", "issue", "join", "settled", "terminal", "until", "until_async"]
