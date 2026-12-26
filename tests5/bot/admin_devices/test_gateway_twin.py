"""Карточка устройства-шлюза без слота (двойник в окне переезда профилей) у администратора: факты без действий;
обычное устройство — как прежде.

Цена ошибки: кнопки удаления, блокировки и передачи у устройства, которым, пока идёт переезд, управлять нельзя, — каждая
кончается отказом агента.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.bot.callbacks import BlockCB, DelDeviceCB, DeviceCB
from awgbot.render.devices import card as card_words
from tests5.bot.admin_devices._stand import ADMIN, admin_on, bodies, press
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP


def _world(gateway: bool):
    async def build(w) -> None:
        await WP.quiet(w)
        dev = await P.device(w, w.admin, A.ADM, "NASPi")
        if gateway:
            w.inner("devices").gateway_put(dev.id, True)      # отметка шлюза есть, слота нет
        await W.seen(w, w.admin, "Admin")
    return build


@pytest.mark.parametrize("gateway", [True, False], ids=["twin", "plain"])
async def test_a_gateway_device_without_a_slot_is_facts_without_actions(gateway, tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir, _world(gateway)) as s:
        dev = next(d for d in await s.world.wire(ADMIN, devices_api.Api, "devices", "all") if d.name == "NASPi")
        await press(s, DeviceCB(action="open", device_id=int(dev.id)))
        shown = bodies(s)[-1]
    assert (card_words.TWIN in shown) is gateway and "NASPi" in shown
    for action in (DelDeviceCB(device_id=int(dev.id)).pack(), f"{BlockCB.__prefix__}:"):
        assert (action in shown) is not gateway, action
