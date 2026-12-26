"""Списки устройств администратора — эталоны 4.2.0 на стенде над собранной ролью сервера: «📱 Мои устройства»
(два устройства, пусто, лимит занят, вторая страница из тринадцати, шлюз вверху со своим значком — на стенде двух ролей со слотом
«NASPi»), «📦 Без владельца» (пир, заведённый мимо бота, пусто, ссылка `/start unassigned`, кнопка уведомления о таком пире),
устройства профиля с пределом мест и без него.

Цена ошибки: администратор не видит своих устройств или видит чужие, шлюз теряется среди устройств, вторая страница
теряет устройства, пир мимо бота не отличить от заведённого ботом, число мест профиля врёт.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.users import api as users_api
from awgbot.bot import paging
from awgbot.bot.callbacks import NoteCB
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_devices as WD
from tests5.bot.screens.kit import world_pair as WPair
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.pair import Pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_profile_card import _paired, _take_paired

READY = (start(""),)
MINE = press("m:devices")
NAS, PI4 = 7, 8                               # устройства шлюзов администратора — следом за типичной установкой


def _shot(sid: str, steps: tuple, world: WorldFn, ready: tuple = READY) -> Shot:
    return Shot(sid, "admin", steps, world, catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


def ks_many(limit: int, *, paused: bool = False) -> WorldFn:
    """У Ксюши девять устройств (4.2.0: `_ks_many`, без шлюза — номера 3, 4, 7…13); `limit` — её предел мест;
    `paused` — она на своей паузе (4.2.0: `_ks_many_paused`)."""
    async def build(w: World) -> None:
        await A.people(w)
        await w.wire(w.admin, users_api.Api, "users", "limit_put", A.KS, limit, False)
        for name in WP.MORE:
            await P.device(w, WD.KS_TG, A.KS, name)
        if paused:
            await P.pause(w, WD.KS_TG, A.KS, 7)
    return build


async def gw_online(p: Pair) -> None:
    """Типичная установка без «на связи», у администратора ещё «NASPi» в слоте шлюза и «Pi4» без слота (4.2.0:
    `_gw_online` — `_slots(1)`, iPhone не на связи)."""
    w = p.server.world
    await A.base(w)
    await A.routing(w)
    await A.crowd(w, online=False)
    nas = await P.device(w, w.admin, A.ADM, A.GATEWAY)
    pi4 = await P.device(w, w.admin, A.ADM, "Pi4")
    assert (nas.id, pi4.id) == (NAS, PI4)
    await WPair.join(p, 0, device=nas.id)
    await WPair.alive(p)


async def _mine_many(w: World) -> None:
    """Тринадцать своих устройств: двенадцать ещё помещаются на одну страницу."""
    await WD.admin_many(w)
    await P.device(w, w.admin, A.ADM, "Часы")


async def _lent_full(w: World) -> None:
    """Предел занят, одно из двух — у друга."""
    await WD.self_limited(w)
    await P.invite(w, w.admin, await w.wire(w.admin, devices_api.Api, "devices", "get", 2))


ADDED = {"adm.devices.full": "мои устройства: лимит занят, приглашение другу ждёт"}
ALONE = (
    _shot("adm.devices", (MINE,), WP.people),
    _shot("adm.devices.empty", (MINE,), WP.quiet),
    _shot("adm.devices.page2", (MINE, press("pg|devices|0|1|m:devices")), _mine_many),
    Shot("adm.devices.full", "admin", (MINE,), _lent_full, ADDED["adm.devices.full"], me=ADMIN, ready=READY),
    _shot("adm.unassigned", (press("m:unassigned"),), WD.people_devices),
    _shot("adm.unassigned.empty", (press("m:unassigned"),), WP.quiet),
    _shot("adm.note.unassigned", (press(NoteCB(kind="unassigned", ref=0).pack()),), WD.people_devices),
    _shot("adm.cl.devices", (press(f"c:devices:{A.KS}"),), ks_many(10)),
    _shot("adm.cl.devices.unlimited", (press(f"c:devices:{A.KS}"),), ks_many(0, paused=True)),
)
LINK = _shot("adm.link.unassigned", (start("unassigned"),), None, ready=())
PAIRED = (_paired("adm.devices.gw", (MINE,), gw_online),)
SHOTS = ALONE + (LINK,) + tuple(c[0] for c in PAIRED)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_the_device_lists_are_what_the_admin_saw_in_the_previous_version(shot, tmp_path, monkeypatch, sockdir):
    monkeypatch.setattr(paging, "_pages", {})
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


async def test_the_unassigned_link_is_what_the_admin_saw_in_the_previous_version(tmp_path, monkeypatch, sockdir):
    """Ссылка в чате без живого меню: администратор писал боту, уведомления об активации людей мира доставлены до
    неё, как в 4.2.0."""
    monkeypatch.setattr(paging, "_pages", {})
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await WD.people_devices(s.world)
        await W.seen(s.world, s.world.admin, "Admin")
        await s.bot.deliver()
        block = await take(LINK, s)
    catalog.check(LINK.role, {LINK.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_gateway_is_on_top_of_the_admin_devices_with_its_own_sign(case, tmp_path, monkeypatch, sockdir):
    monkeypatch.setattr(paging, "_pages", {})
    shot, world = case
    block = await _take_paired(tmp_path, monkeypatch, sockdir, shot, world)
    catalog.check(shot.role, {shot.id: block})
