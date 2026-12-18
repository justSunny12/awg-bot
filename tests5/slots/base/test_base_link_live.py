"""Развёртывание обвязки маршрутизации и следующая команда подключения — в одном процессе агента: линк обвязки,
записанный развёртыванием, действует сразу, без перезапуска.

Цена ошибки: после развёртывания доступа через шлюзы новый шлюз не подключить до перезапуска агента — номер слота
следующей команды отвергнут как «не развёрнуто».
"""
from __future__ import annotations

from awgbot.agent.slots import api as slots_api
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.pair import pair
from tests5.bot.screens.kit.world_updates import Releases


async def test_after_provisioning_the_next_join_slot_is_given_without_a_restart(tmp_path, monkeypatch, sockdir):
    """Сервер пары — со своим установщиком хоста: номер слота спрашивает и занятость установки."""
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        w = p.server.world
        await A.base(w)
        await A.routing(w)
        slot = (await w.wire(w.admin, slots_api.Api, "slots", "join_peek")).slot
    assert int(slot) == 1
