"""Панель шлюза на стенде двух ролей — эталоны 4.2.0, которым нужен сеанс канала с сервером: роль слота от
сервера, пометка шлюза, VPN-транзит документом сервера. Шлюз подключён сопряжением, сессии открыты во время
снимка, сводка здоровья — из фактов, которые монитор шлюза читает после подключения (конфиги от сервера).

Цена ошибки: администратор шлюза видит «несёт трафик», когда сервер его не назначил, или не видит, что шлюз в
боте сервера не подключён; панель, сверенная по подставленному слову сервера, зелёная там, где в работе сервер
сказал бы другое.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.slots import api as slots_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit.agent import ZONE
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, start, take
from tests5.bot.screens.kit.world import ADMIN

YEKT = ZoneInfo("Asia/Yekaterinburg")
NOW = datetime(2026, 9, 15, 12, 0, tzinfo=YEKT)          # «сейчас» эталонов 4.2.0
TICK = NOW - timedelta(minutes=2)                        # такт монитора шлюза 2 мин назад
AGE = 40                                                 # рукопожатие линка — за 40 с до такта
# подсеть за шлюзом от администратора сервера: только частная (публичную сервер отвергает), на панели её нет
LAN = "192.168.88.0/24"


async def _panel(p: Pair, *, transit: bool = False, carry: bool = False, mark: str = "confirmed") -> int:
    """Шлюз подключён к серверу «awg-srv» с развёрнутым доступом через шлюзы; `transit` — администратор сервера
    задал локальную подсеть шлюза и включил VPN-транзит (уезжает документом); `carry` — серия удачных тактов
    живости сервера; `mark` — пометка устройства у скрипта обвязки шлюза (факт хоста). К такту `TICK` линк и
    аплинк рукопожались за `AGE` с, монитор шлюза замерил хост; часы — на `NOW`. Нужно `p.sessions()`."""
    w = p.server.world
    await WA.base(w)
    await WA.routing(w)
    slot = await WP.join(p)
    if transit:
        await w.wire(w.admin, slots_api.Api, "slots", "lan_nets", slot, LAN)
        await w.wire(w.admin, slots_api.Api, "slots", "lan_mode", slot, True)
        await WP.settled(p, 0, slot)
    if carry:
        await WP.alive(p, uplink=True)
    p.gateway.agent.model.mark = mark
    W.at(w, TICK - timedelta(seconds=AGE))
    p.wires[0].beat(p.now())
    W.at(w, TICK)
    g = p.gateway.world
    await W.measure(g)
    await g.wire(g.admin, mon_api.Api, "gw.mon", "refresh")
    W.at(w, NOW)
    return slot


def _shot(sid: str) -> Shot:
    return Shot(sid, "gateway", (press("gw:panel:"),), None, catalog.load("gateway")[sid][0], me=ADMIN,
                ready=(start(""),), zone=ZONE)


async def test_a_gateway_carrying_traffic_with_transit_is_what_the_admin_saw(tmp_path, monkeypatch, sockdir):
    shot = _shot("gw.panel.channel.active")
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": WP.Releases()}) as p:
        with p.sessions():
            slot = await _panel(p, transit=True, carry=True)
            block = await take(shot, p.gateway)
        active = p.server.agent.api("routing").active()
    assert active.slot == slot
    catalog.check(shot.role, {shot.id: block})


async def test_an_unmarked_gateway_online_is_what_the_admin_saw(tmp_path, monkeypatch, sockdir, caplog):
    shot = _shot("gw.panel.unmarked.online")
    caplog.set_level(logging.INFO)
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": WP.Releases()}) as p:
        with p.sessions():
            await _panel(p, mark="unmarked")
            block = await take(shot, p.gateway)
            server = p.gateway.agent.api("gw.channel").server()
    # сервер назвал роль, а панель её не говорит: шлюз, которого сервер не назначил, трафик не несёт
    assert server.role is not None
    catalog.check(shot.role, {shot.id: block})
    # до команды подключения конфига линка у шлюза нет: сессия канала молча ждёт, а не жалуется на конфиг
    loud = [r.getMessage() for r in caplog.records
            if r.levelno >= logging.WARNING and r.pathname.endswith("gw/channel/client.py")]
    assert loud == []


SHOTS = (_shot("gw.panel.channel.active"), _shot("gw.panel.unmarked.online"))   # для потолка «эталон без сценария»
