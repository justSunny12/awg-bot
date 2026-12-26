"""«🩺 Здоровье» шлюза и «🚑 Восстановить» администратора — эталоны на стенде двух ролей (сервер и шлюз, подключённый
сопряжением, доступ через шлюзы развёрнут и включён): живой замер у здорового шлюза и у шлюза с бедами (выход наружу
не проходит, SMART сообщает о сбое, недонапряжение сейчас), связи со шлюзом нет, вопрос «Восстановить?» над
«Здоровьем» несущего трафик шлюза и его «да». Показания и проверки снимает агент шлюза над моделью хоста; прочие
исходы восстановления, сроки замера и отказы — поведением (`tests5/bot/gateways/test_health.py`).

Цена ошибки: администратор видит «проблем нет» у шлюза, который не выходит наружу, или «Восстановить» у шлюза без
связи; вопрос не говорит, что РФ-доступ прервётся.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.health import api as health_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit.host_gw import GatewayHost
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Step, press, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

PairWorld = Callable[[Pair], Awaitable[None]]
SLOT = 1                                   # первый шлюз пары — первый слот
OPEN = press(f"gws:health:{SLOT}:")
ASK = press(f"gws:repair:{SLOT}:health")
# беды хоста шлюза: проба наружу не проходит, SMART корня — сбой, слово питания — недонапряжение сейчас и с загрузки
SICK = dict(egress=False, root_dev="/dev/sda", smart_verdict="FAIL", throttle_word=0x1_0001)


async def gateway(p: Pair) -> None:
    """Администратор, развёрнутый и включённый доступ, шлюз подключён сопряжением и несёт трафик (серия удачных тактов
    живости); его агент замерил ресурсы."""
    w = p.server.world
    await A.base(w)
    await A.routing(w)
    slot = await WP.join(p, 0)
    assert slot == SLOT
    await WP.alive(p, uplink=True)
    await w.wire(w.admin, health_api.Api, "health", "measure", to=slot)
    await WP.tick(p.gateway, "gw.mon.tick")


def _shot(sid: str, title: str, steps: tuple[Step, ...], ready: tuple[Step, ...] = ()) -> Shot:
    return Shot(sid, "admin", steps, None, title, me=ADMIN, ready=(start(""), *ready))


# у 4.2.0 «Здоровье» и «Восстановить» были у бота шлюза: у администратора сервера экранов не было
ADDED = {"adm.gw.health", "adm.gw.health.bad", "adm.gw.health.nolink", "adm.gw.repair", "adm.gw.repair.yes"}
REMOVED: set[str] = set()
# (снимок, беды хоста шлюза, на связи ли шлюз во время снимка)
CASES: tuple[tuple[Shot, dict[str, object], bool], ...] = (
    (_shot("adm.gw.health", "здоровье шлюза: проблем нет", (OPEN,)), {}, True),
    (_shot("adm.gw.health.bad", "здоровье шлюза: выход наружу, SMART и питание", (OPEN,)), SICK, True),
    (_shot("adm.gw.health.nolink", "здоровье шлюза без связи — одна строка", (OPEN,)), {}, False),
    (_shot("adm.gw.repair", "восстановить шлюз, несущий трафик? — вопрос над «Здоровьем»", (ASK,), (OPEN,)), SICK, True),
    (_shot("adm.gw.repair.yes", "шлюз восстановлен", (press(f"gws:repair_yes:{SLOT}:health"),), (OPEN, ASK)), SICK,
     True),
)
SHOTS = tuple(c[0] for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_the_gateway_health_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, sick, online = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, gateway=GatewayHost(joined=False, **sick),
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await gateway(p)
            if online:
                block = await take(shot, p.server)
        if not online:
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
