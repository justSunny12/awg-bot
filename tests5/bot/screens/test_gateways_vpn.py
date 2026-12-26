"""«🔀 VPN за шлюзом» администратора — эталоны на стенде двух ролей: шлюз «NASPi» подключён сопряжением; выключен без
подсетей, включён со своими доменами, ввод своих доменов с отказами, шлюз не на связи. Подсети и режим задаёт
администратор сервера операциями, как из чата; свои домены в файлах шлюза — модель его хоста.

Цена ошибки: администратор видит «работает» у шлюза, который не ответил; «включить» без подсетей ведёт к вопросу, который
нечем исполнить; не принятый домен считается добавленным.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.core.lan.model import OwnLists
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
OPEN = press("gws:vpn:1:")
READY = (start(""),)
TUNNEL = press("gws:own_vpn:1:")
PairWorld = Callable[[Pair], Awaitable[None]]


def gateway(*, transit: bool = False, own: OwnLists | None = None) -> PairWorld:
    """Администратор и шлюз «NASPi», подключённый сопряжением; `transit` — подсеть задана и VPN за шлюзом включён
    (уезжает документом), `own` — свои домены в файлах шлюза (монитор шлюза их счёл)."""
    async def build(p: Pair) -> None:
        w = p.server.world
        await A.base(w)
        await A.routing(w)
        await WPF._gateway(p)
        if transit:
            await w.wire(w.admin, slots_api.Api, "slots", "lan_nets", 1, LAN)
            await w.wire(w.admin, slots_api.Api, "slots", "lan_mode", 1, True)
            await WP.settled(p, 0, 1)
        if own is not None:
            host = p.gateway.agent.host
            model = p.gateway.agent.model
            counted = replace(model.lists_state(), own_vpn=len(own.vpn), own_ru=len(own.ru))
            host.reset("lan.domain_list").answer_with("lan.domain_list", lambda: own)
            host.reset("lan.lists_state").answer_with("lan.lists_state", lambda: counted)
            await WP.tick(p.gateway, "gw.mon.tick")
            await WP.tick(p.gateway, "gw.mon.push")
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, steps: tuple, title: str, ready: tuple = READY) -> Shot:
    return Shot(sid, "admin", steps, None, title, me=ADMIN, ready=ready)


OWN = OwnLists(vpn=("youtube.com", "chatgpt.com"), ru=("sberbank.ru",))
# раздел жил у бота шлюза; у сервера 4.2.0 его не было
ADDED = {"adm.gw.vpn", "adm.gw.vpn.on", "adm.gw.vpn.add.bad", "adm.gw.vpn.offline"}
REMOVED: set[str] = set()
PAIRED: tuple[tuple[Shot, PairWorld, bool], ...] = (
    (_shot("adm.gw.vpn", (OPEN,), "VPN за шлюзом: выключен, подсетей нет — «включить» окном"), gateway(), True),
    (_shot("adm.gw.vpn.on", (OPEN,), "VPN за шлюзом: включён, свои домены «напрямую» и «в туннель»"),
     gateway(transit=True, own=OWN), True),
    (_shot("adm.gw.vpn.add.bad", (text("sber ozon_ru 192.0.2.10"),), "свои домены: не домены названы, ввод жив",
           (*READY, OPEN, TUNNEL)), gateway(), True),
    (_shot("adm.gw.vpn.offline", (OPEN,), "VPN за шлюзом: шлюз не на связи — режим есть, прочее «нет связи»"),
     gateway(), False),
)
SHOTS = tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_vpn_behind_the_gateway_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, world, online = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            if online:
                block = await take(shot, p.server)
        if not online:
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
