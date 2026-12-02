"""Мир двух ролей: слот — только сопряжением, через агентов обеих сторон.

    async with pair(tmp_path, monkeypatch, sockdir) as p:
        await world_admin.base(p.server.world)
        await world_gw.admin(p.gateway.world)
        with p.sessions():
            slot = await join(p)                   # команда от администратора сервера → терминал шлюза → код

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
from typing import Any, Awaitable, Callable

from awgbot.agent import serve
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.join.model import Progress
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import BotChoice, Issued, JoinVerdict
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates._net import Reply
from awgbot.proto.transport.inproc import InProc
from tools import agentcli

from .agent import Agent
from .pair import Pair

WAIT_S = 10.0                          # предел провала: событие второй стороны так и не пришло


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


async def issue(p: Pair, gateway: int = 0) -> Issued:
    """Команда подключения нового слота от администратора сервера с токеном бота шлюза `gateway` пары."""
    w = p.server.world
    await w.wire(w.admin, updates_api.Api, "updates", "check")
    slot = await w.wire(w.admin, slots_api.Api, "slots", "join_peek")
    await w.wire(w.admin, slots_api.Api, "slots", "join_bot_put", slot, p.gateways[gateway].bot.token, None)
    got: Issued = await w.wire(w.admin, slots_api.Api, "slots", "join_issue", "new", None, None,
                               BotChoice(token=None, keep=True))
    return got


async def join(p: Pair, gateway: int = 0) -> int:
    """Слот шлюза `gateway` пары сопряжением до принятого кода: строка слота у сервера, шлюз вышел из фазы
    сверки. Нужно `p.sessions()` (слушатель канала сервера и сессия шлюза). Ответ — номер слота. Доведение (смена
    ключей и первый документ `gw.cfg`) идёт тактами сторон — его сценарии зовут сами."""
    issued = await issue(p, gateway)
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


def _code(term: join_api.Api) -> Progress | None:
    got = term.progress()
    return got if got is not None and got.code else None


def _phase(term: join_api.Api) -> str:
    got = term.progress()
    return "" if got is None else got.phase


__all__ = ["WAIT_S", "issue", "join", "terminal", "until", "until_async"]
