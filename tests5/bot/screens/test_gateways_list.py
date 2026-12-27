"""«🛰 Шлюзы» администратора — эталоны: доступ через шлюзы не развёрнут и выключен — на стенде роли сервера; один и два шлюза,
подпись места, автопереключение тумблером, включение доступа и связь подсетей — на стенде двух ролей: шлюзы подключены
сопряжением, «на связи» — по тактам живости над проводами линков. Доступ, подписи и VPN за шлюзом пишет сам администратор
операциями, как из чата.

Цена ошибки: администратор видит «работает» и шлюзы, когда доступ не развёрнут; тумблер автопереключения показывает не
то положение, что записано; адреса подсетей соседей — не те, что сервер раздал шлюзам.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import ENABLED, FAILOVER
from awgbot.agent.settings import api as settings_api
from awgbot.agent.slots import api as slots_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

OPEN = press("set:rt:open::")
READY = (start(""),)
HERE = (start(""), OPEN)
PI4 = "Pi4"                                    # второй шлюз эталонов: устройство администратора
LANS = ("192.168.88.0/24", "192.168.1.0/24")   # локальные подсети шлюзов: частные, разные


def alone(*, routed: bool) -> WorldFn:
    """Установка без шлюзов; `routed` — доступ развёрнут кнопкой «🚀 Развернуть» (включить его не на чем)."""
    async def build(w: World) -> None:
        await A.base(w)
        if routed:
            await A.routing(w)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


@dataclass(frozen=True)
class Gws:
    """Мир со шлюзами: «NASPi» — слот 1, «Pi4» (`second`) — слот 2. `label` — подпись NASPi; `failover` —
    автопереключение; `enabled` — доступ включён к снимку; `transit` — у обоих шлюзов локальная подсеть и VPN за шлюзом."""
    second: bool = True
    label: str = ""
    failover: bool = True
    enabled: bool = True
    transit: bool = False


async def _gws(p: Pair, g: Gws) -> None:
    w = p.server.world
    await A.base(w)
    await A.routing(w)
    if not g.failover:
        await w.wire(w.admin, settings_api.Api, "settings", "set", FAILOVER.key, "false")
    nas = await P.device(w, w.admin, A.ADM, A.GATEWAY)
    pi4 = await P.device(w, w.admin, A.ADM, PI4) if g.second else None
    slots = [await WP.join(p, 0, device=nas.id)]
    if g.label:
        await w.wire(w.admin, slots_api.Api, "slots", "label", slots[0], g.label)
    if pi4 is not None:
        slots.append(await WP.join(p, 1, device=pi4.id))
    if g.transit:
        for i, slot in enumerate(slots):
            await w.wire(w.admin, slots_api.Api, "slots", "lan_nets", slot, LANS[i])
            await w.wire(w.admin, slots_api.Api, "slots", "lan_mode", slot, True)
        for i, slot in enumerate(slots):
            await WP.settled(p, i, slot)
    await WP.alive(p)
    if not g.enabled:
        await w.wire(w.admin, routing_api.Api, "routing", "enabled_put", False)
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


def _shot(sid: str, steps: tuple, world: WorldFn | None = None, ready: tuple = READY, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


ADDED = {"adm.rt.path"}                      # у 4.2.0 проверки пути в чате не было
REMOVED = {
    # «ждёт перезапуска» стенд не собирает: развёртывание пишет линк обвязки само, и запись действует сразу; включённым без
    # шлюзов доступ не бывает: без них включение отказано, уход последнего его выключает. Оба состояния, развёртывание и
    # отказ его самопроверки — tests5/bot/gateways/test_list.py
    "adm.rt.asleep", "adm.rt.empty",
    # живость строк — те же слова, что у шлюзов на главной (эталоны adm.main.gw.*); кому предложено «переключить», молчащий
    # и свежий шлюз — test_list.py; кнопок «▶️ Переключить на …» больше нет: слово «переключить» стоит в строке резерва
    "adm.rt.two.down", "adm.rt.two.down.long", "adm.rt.two.long_name", "adm.rt.two.label.long", "adm.rt.one.fresh",
    "adm.rt.enable.down",
    # «➕ Резерв» потолок при показе не спрашивает: его говорит нажатие окном
    "adm.rt.one.ceiling",
    # кнопки прежних сообщений: подразделов «Мониторинг» и «перед выпуском файла», файла первого применения, тумблера
    # автопереключения и SMB в туннеле под списком шлюзов в 5.0.0 нет — общий ответ устаревшей кнопке
    "adm.rt.mon.old", "adm.rt.mon.failover", "adm.rt.bundle.old", "adm.gw.bundle.home", "adm.gw.bundle.menu.old",
    "adm.gw.list.smb.two",
    # «появится со вторым шлюзом» — строка эталона adm.rt.two; адреса в туннеле выключены настройкой с перезапуска, а
    # одинаковые подсети шлюзов различает агент своими адресами — экран показывает их как есть: test_list.py
    "adm.rt.peers.few", "adm.rt.peers.off", "adm.rt.peers.same",
    # худший случай — 15 шлюзов по 64 адреса, стенд двух ролей держит два: шесть адресов и дверь к прочим, страницы,
    # зажим и ссылка отправленных сообщений — test_list.py; «⬅️ Назад» на экране нет — путь шагами
    "adm.list.peernets.rt", "adm.list.peernets.p1", "adm.list.peernets.p2", "adm.list.peernets.p3",
    "adm.list.peernets.p4", "adm.list.peernets.p5", "adm.list.peernets.clamp", "adm.list.peernets.back",
}
SHOTS_ALONE = (
    _shot("adm.rt.provision", (OPEN,), alone(routed=False)),
    _shot("adm.rt.off", (OPEN,), alone(routed=True), title="РФ-доступ развёрнут и выключен: шлюзов нет — подключить"),
    _shot("adm.list.peernets.few", (start("list-peernets"),), alone(routed=True)),
)
FAILOVER_ON = press(f"set:rt:toggle:{FAILOVER.key}:on")
PAIRED: tuple[tuple[Shot, Gws], ...] = (
    (_shot("adm.rt.one", (OPEN,)), Gws(second=False)),
    (_shot("adm.rt.two", (OPEN,)), Gws()),
    (_shot("adm.rt.two.label", (OPEN,)), Gws(label="дача")),
    (_shot("adm.gw.failover.off", (press(f"set:rt:toggle:{FAILOVER.key}:off"),), ready=HERE), Gws()),
    (_shot("adm.gw.failover", (FAILOVER_ON,), ready=HERE), Gws(failover=False)),
    (_shot("adm.rt.enable", (press(f"set:rt:toggle:{ENABLED.key}:on"),), ready=HERE), Gws(second=False, enabled=False)),
    (_shot("adm.rt.peers.ok", (OPEN,)), Gws(transit=True)),
    (_shot("adm.rt.path", (press("set:rt:do:path:"),), ready=HERE, title="«🔎 Проверить путь» — слои пути через активный шлюз"),
     Gws()),
)
SHOTS = SHOTS_ALONE + tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("shot", SHOTS_ALONE, ids=[s.id for s in SHOTS_ALONE])
async def test_the_gateways_without_one_are_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_gateways_are_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, g = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, gateways=2 if g.second else 1,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await _gws(p, g)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
