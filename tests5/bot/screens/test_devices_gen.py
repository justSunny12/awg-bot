"""Выдача конфига администратором — эталоны 4.2.0: ряд выдачи главной (выбор при нескольких своих устройствах, сразу
при одном), ссылка, QR и файл устройства, диалог устройства, добавленного не ботом, кнопки старого образца «📱 Мои
устройства» (выбор всегда, шлюза в нём нет, только шлюз — выдавать нечего) и старая «Выдать конфиг» профиля (карточка,
у профиля администратора — главная). Тело ссылки `vpn://` сравнивается маской: ключи мира свои.

Цена ошибки: ссылка уходит не тому устройству или шлюзу, меню над выданным остаётся вторым живым, у пира без ключа
вместо объяснения — внутренняя ошибка.
"""
from __future__ import annotations

from typing import Awaitable, Callable

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_devices as WD
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

READY = (start(""),)
PI4 = 8                                         # третье устройство администратора — следом за шлюзом «NASPi»


def _alone(sid: str, data: str, world) -> Shot:
    return Shot(sid, "admin", (press(data),), world, catalog.load("admin")[sid][0], me=ADMIN, ready=READY)


ALONE = (
    _alone("adm.gen.pick", "m:gen_link", A.people),
    _alone("adm.gen.link", "m:gen_link", WD.admin_one),
    _alone("adm.gen.qr", f"d:gen_qr:{WD.IPHONE}", A.people),
    _alone("adm.gen.file", f"d:gen_file:{WD.PHONE}", A.people),
    _alone("adm.gen.unmanaged", f"d:gen_link:{WD.UNMANAGED}", WD.unmanaged),
    _alone("adm.gen.link.client", f"d:gen_link:{WD.PHONE}", A.people),
    _alone("adm.self.gen_qr", "as:gen_qr", A.people),
    _alone("adm.self.gen_file", "as:gen_file", A.people),
)

PairWorld = Callable[[Pair], Awaitable[None]]


async def gw_only(p: Pair) -> None:
    """Единственное устройство администратора — шлюз «NASPi» в слоте (4.2.0: `_gw_only`)."""
    await A.carried(p, people=False)


async def with_pi4(p: Pair) -> None:
    """Типичная установка со шлюзом «NASPi» и ещё одно устройство администратора «Pi4» (4.2.0: `_slots(1)`)."""
    await WP.carried_late(p)
    w = p.server.world
    assert (await P.device(w, w.admin, A.ADM, "Pi4")).id == PI4


def _paired(sid: str, data: str, world: PairWorld) -> tuple[Shot, PairWorld]:
    return _alone(sid, data, None), world


PAIRED: tuple[tuple[Shot, PairWorld], ...] = (
    _paired("adm.self.gen_link.gw_only", "as:gen_link", gw_only),
    _paired("adm.self.gen_link.gw", "as:gen_link", with_pi4),
    _paired("adm.cl.gen_for", f"c:gen_for:{WP.KS}", WP.carried_late),
    _paired("adm.cl.gen_for.admin", f"c:gen_for:{WP.ADM}", WP.main_carried),
)
SHOTS = ALONE + tuple(c[0] for c in PAIRED)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_issuing_is_what_the_admin_saw_in_the_previous_version(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_issuing_with_a_gateway_is_what_the_admin_saw_in_the_previous_version(case, tmp_path, monkeypatch,
                                                                                    sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
