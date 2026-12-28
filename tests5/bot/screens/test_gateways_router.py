"""Включить или выключить VPN за шлюзом, «🛜 Настройка роутера» и «🔀 Адреса в туннеле» администратора — эталоны на стенде
двух ролей: шлюз «NASPi» подключён сопряжением, подсеть задана; вопрос в обе стороны, «да» на связи и без неё, повтор
при уже включённом, команды MikroTik и OpenWrt с адресом шлюза и без связи, адреса в туннеле. Подсети и режим задаёт
администратор сервера операциями, как из чата.

Цена ошибки: в командах роутеру не тот адрес или подсеть, а заглушка не названа; администратор считает, что шлюз уже
применил режим, когда тот не на связи; «включить» включённого открывает вопрос.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from awgbot.agent.slots import api as slots_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_profiles as WPF
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, start, take, text
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

LAN = "192.168.88.0/24"
READY = (start(""),)
ASK_ON, ASK_OFF = press("gws:lan_ask:1:on"), press("gws:lan_ask:1:off")
YES_ON, YES_OFF = press("gws:lan_yes:1:on"), press("gws:lan_yes:1:off")
ROUTER = press("gws:router:1:")
PairWorld = Callable[[Pair], Awaitable[None]]


def gateway(*, transit: bool, nets: bool = True) -> PairWorld:
    """Администратор и шлюз «NASPi», подключённый сопряжением, с подсетью (`nets`); `transit` — VPN за шлюзом включён и уехал
    документом."""
    async def build(p: Pair) -> None:
        w = p.server.world
        model: Any = p.gateway.agent.model
        model.stands = LAN
        await A.base(w)
        await A.routing(w)
        await WPF._gateway(p)
        if nets:
            await w.wire(w.admin, slots_api.Api, "slots", "lan_nets", 1, LAN)
        if transit:
            await w.wire(w.admin, slots_api.Api, "slots", "lan_mode", 1, True)
        await WP.settled(p, 0, 1)
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, steps: tuple, title: str, ready: tuple = READY) -> Shot:
    return Shot(sid, "admin", steps, None, title, me=ADMIN, ready=ready)


ADDED = {"adm.gw.lan_ask.other", "adm.gw.lan_ask.typed", "adm.gw.lan_ask.unknown",    # подсеть из вопроса
         "adm.gw.tunnel"}                # адреса в туннеле жили у бота шлюза; у сервера 4.2.0 их не было
REMOVED = {
    # второго шлюза с VPN за шлюзом стенд двух ролей не даёт: связь подсетей в вопросе — поведением
    "adm.gw.lan_ask.peers",
    # исход выключения не зависит от того, что шлюз сообщил каналу: тот же экран, что adm.gw.lan_yes.off
    "adm.gw.lan_yes.ch.live",
}
OFF, ON, BARE = gateway(transit=False), gateway(transit=True), gateway(transit=False, nets=False)
OTHER = press("gws:lan_other:1:")
PAIRED: tuple[tuple[Shot, PairWorld, bool], ...] = (
    (_shot("adm.gw.lan_ask", (ASK_ON,), "включить VPN за шлюзом? — свой резолвер не задан"), OFF, True),
    (_shot("adm.gw.lan_ask.nonet", (ASK_ON,), "включить VPN за шлюзом? — подсеть назвал сам шлюз"), BARE, True),
    (_shot("adm.gw.lan_ask.other", (OTHER,), "другая подсеть — ввод на том же экране", (*READY, ASK_ON)), BARE, True),
    (_shot("adm.gw.lan_ask.typed", (text("172.16.5.0/24"),), "другая подсеть прислана — тот же вопрос с ней",
           (*READY, ASK_ON, OTHER)), BARE, True),
    (_shot("adm.gw.lan_ask.unknown", (ASK_ON,), "шлюз не на связи и подсетей нет — ввод сразу"), BARE, False),
    (_shot("adm.gw.lan_ask.off", (ASK_OFF,), "выключить VPN за шлюзом?"), ON, True),
    (_shot("adm.gw.lan_yes", (YES_ON,), "включён без связи со шлюзом — применит, когда появится; команды с заглушкой",
           (*READY, ASK_ON)), OFF, False),
    (_shot("adm.gw.lan_yes.router", (YES_ON,), "включён — сразу «🛜 Настройка роутера»: адрес шлюз называет, применив настройки",
           (*READY, ASK_ON)), OFF, True),
    (_shot("adm.gw.lan_yes.off", (YES_OFF,), "выключен — шлюз применит сам; экран VPN за шлюзом", (*READY, ASK_OFF)),
     ON, True),
    (_shot("adm.gw.lan_yes.again", (ASK_ON,), "«включить» прежнего экрана при включённом — «Уже включён», вопроса нет"),
     ON, True),
    (_shot("adm.gw.router", (ROUTER,), "настройка роутера: MikroTik, шлюз не на связи — адрес заглушкой"), ON, False),
    (_shot("adm.gw.router.ow", (press("gws:router:1:ow"),), "настройка роутера: OpenWrt"), ON, True),
    (_shot("adm.gw.router.addr", (ROUTER,), "настройка роутера: MikroTik с адресом шлюза"), ON, True),
    (_shot("adm.gw.tunnel", (press("gws:tunnel:1:"),), "адреса в туннеле, какими их знает шлюз"), ON, True),
)
SHOTS = tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_vpn_mode_and_router_commands_are_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, world, online = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            if online:
                block = await take(shot, p.server)
        if not online:
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
