"""Главная администратора (`bot/handlers/admin/panel.render`) над подставным агентом: кто несёт трафик и жив ли
резерв — чтения `routing.active`, `routing.slots`, `slots.list` в той же пачке, что прочие; имена шлюзов — из
перечня слотов, резерв «недоступен» и «мёртв» — одно состояние; отказ любого из трёх — как у прочих чтений пачки;
доступ, которого администратор не видит, строки не даёт и при шлюзах.

Цена ошибки: главная ходит к агенту лишними запросами, называет шлюз номером вместо имени, по-разному показывает
одинаково не отвечающий резерв или рисуется при отказе чтения без строки шлюзов.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator

import pytest

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState, Progress
from awgbot.proto.types import IfName
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active, SlotHealth, Subject
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, Online, RfState, Total
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import UpdatesState
from awgbot.bot.agent import Link, acting
from awgbot.bot.api import UiPort
from awgbot.bot.handlers.admin import panel
from awgbot.bot.store import open_store
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.panel import admin as words
from tests5.bot._agent import Agent, sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import BOT_ID, admin
from tests5.kit.tg import Tg

USER = "alpha_bot"
PROFILE = 2
NOW = datetime(2026, 9, 15, 7, tzinfo=timezone.utc)
GW_OPS = {"routing.active", "routing.slots", "slots.list"}


def _slot(n: int, name: str, label: str = "") -> Slot:
    return Slot(id=n, device=10 + n, name=name, label=label, link=f"awg-gw{n}", lan_mode=False,
                lan_subnets=[], replacing=False, usable=True, created_at="2026-09-01T12:00:00+05:00")


def _health(n: int, standing: str) -> SlotHealth:
    return SlotHealth(slot=n, standing=standing, verdict=None, bad_for=0, down_since=None,
                      up_streak=3 if standing == "alive" else 0, stable=standing == "alive")


def _narrow(api: type, *names: str) -> type:
    """Договор, суженный до нужных операций: подставной агент не обязан передавать по проводу операции модуля,
    которых бот не зовёт."""
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


class Stand:
    def __init__(self, sockdir: str) -> None:
        self.agent = Agent(os.path.join(sockdir, "agent.sock"))
        zero = Flow(rx=0, tx=0)
        self.peers = self.agent.module("peers", peers_api.Service).answer("alive", Alive(ok=True, at=None,
                                                                                          down_since=None))
        self.agent.module("health", health_api.Api).answer("resources", None)
        self.traffic = self.agent.module("traffic", traffic_api.Api).answer("online", []) \
            .answer("month_total", Total(month=zero, rf_devices=zero, rf_server=zero, rf_outside=0)) \
            .answer("rf_state", RfState(enabled=False, fault=None))
        self.agent.module("subscription", subscription_api.Api).answer("expiring", [])
        self.agent.module("devices", devices_api.Api).answer("unassigned_count", 0)
        self.agent.module("updates", updates_api.Api).answer("state", UpdatesState(
            available="", muted=False, checked=None, skipped=[])).answer("run", None)
        self.migration = self.agent.module("migration", migration_api.Api) \
            .answer("state", MigrationState(stage="off")) \
            .answer("progress", Progress(profiles_done=0, profiles_total=0, devices_done=0, devices_total=0,
                                         gateways_done=0, gateways_total=0, moved=0, complete=False))
        self.routing = self.agent.module("routing", routing_api.Api)
        self.slots = self.agent.module("slots", _narrow(slots_api.Api, "list"))
        self.db = open_store(Path(sockdir) / "ui")
        self.port = UiPort(asyncio.get_running_loop(), db=self.db, bot=BOT_ID, sessions=Tg)
        self.port.named(AdapterInfo(provider="telegram", bot_id=BOT_ID, username=USER, name="Alpha", ok=True))
        self.link = Link(self.port, path=self.agent.path, pause=(0.01, 0.05), ride=0.3)

    def world(self, state: str, carrying: int | None, health: list[SlotHealth], rows: list[Slot]) -> "Stand":
        self.routing.reset("subject").answer("subject", Subject(profile=PROFILE, state=state, devices=[], lent=[],
                                                                 on=0, total=0))
        self.routing.reset("active").answer("active", Active(slot=carrying, switched_at=None, hold=None))
        self.routing.reset("slots").answer("slots", health)
        self.slots.reset("list").answer("list", rows)
        return self

    async def main(self) -> str:
        whom = dataclasses.replace(admin(), profile=PROFILE)
        with acting(whom.actor):
            text, _kb = await panel.render(who=whom, link=self.link, clock=Clock(tz=timezone.utc, now=NOW),
                                           port=self.port)
        return text


@contextlib.asynccontextmanager
async def stand(sockdir: str) -> AsyncIterator[Stand]:
    s = Stand(sockdir)
    s.world("up", None, [], [])
    await s.agent.start()
    try:
        await s.link.start()
        yield s
    finally:
        await s.link.close()
        await s.agent.stop()
        s.db.close()


TWO = [_slot(1, "NASPi"), _slot(2, "Pi4", "офис")]


async def test_the_three_reads_go_in_the_one_batch_of_the_main(sockdir):
    async with stand(sockdir) as s:
        s.world("up", 1, [_health(1, "alive"), _health(2, "alive")], TWO)
        await s.main()
        asked = [op for op, _actor in s.agent.actors]
        assert GW_OPS <= set(asked) and "routing.subject" in asked
        assert s.agent.batches == [len(asked)]


async def test_names_come_from_the_list_of_slots_and_the_carrying_one_is_not_a_reserve(sockdir):
    async with stand(sockdir) as s:
        s.world("up", 2, [_health(2, "alive"), _health(1, "unknown")], TWO)
        text = await s.main()
        want = words.Gateways(words.Gw(slot=2, name="Pi4", label="офис"),
                              [(words.Gw(slot=1, name="NASPi"), "checking")])
        assert words.rf_status_line("up", want, USER) in text


@pytest.mark.parametrize("standing", ["unavailable", "dead"])
async def test_an_unavailable_and_a_dead_reserve_are_one_state(sockdir, standing):
    async with stand(sockdir) as s:
        s.world("up", 1, [_health(1, "alive"), _health(2, standing)], TWO)
        text = await s.main()
        want = words.Gateways(words.Gw(slot=1, name="NASPi"), [(words.Gw(slot=2, name="Pi4", label="офис"), "silent")])
        assert words.rf_status_line("up", want, USER) in text


async def test_nobody_carrying_lists_every_slot_as_a_reserve(sockdir):
    async with stand(sockdir) as s:
        s.world("down", None, [_health(1, "dead"), _health(2, "alive")], TWO)
        text = await s.main()
        want = words.Gateways(None, [(words.Gw(slot=1, name="NASPi"), "silent"),
                                     (words.Gw(slot=2, name="Pi4", label="офис"), "alive")])
        assert words.rf_status_line("down", want, USER) in text


async def test_without_slots_the_main_is_the_one_of_before(sockdir):
    async with stand(sockdir) as s:
        s.world("down", None, [], [])
        text = await s.main()
        assert words.rf_status_line("down") in text and words.GATEWAYS not in text


async def test_a_broken_layer_is_said_on_the_main_with_and_without_slots(sockdir):
    """Самопроверка обвязки не прошла — администратор видит поломку, а не пустое место и не «временно»."""
    async with stand(sockdir) as s:
        for world in ((None, [], []), (1, [_health(1, "alive"), _health(2, "dead")], TWO)):
            s.world("broken", *world)
            text = await s.main()
            assert words.rf_status_line("broken") in text and words.rf_status_line("down") not in text


@pytest.mark.parametrize("state", ["up", "down"])
async def test_access_the_admin_does_not_see_shows_the_same_main_with_and_without_slots(sockdir, state):
    async with stand(sockdir) as s:
        s.world("off", None, [], [])
        bare = await s.main()
        s.world("off", 1, [_health(1, "alive"), _health(2, "dead")], TWO)
        assert await s.main() == bare
        assert words.rf_status_line(state) not in bare


@pytest.mark.parametrize("module, op", [("routing", "active"), ("routing", "slots"), ("slots", "list")])
async def test_a_refused_read_of_gateways_is_refused_like_every_read_of_the_batch(sockdir, module, op):
    async with stand(sockdir) as s:
        s.world("up", 1, [_health(1, "alive")], TWO)
        getattr(s, module).reset(op).refuse(op, "unavailable", {"via": "core"})
        with pytest.raises(RemoteError):
            await s.main()



def _online(device: int, profile: int | None) -> Online:
    return Online(device=device, profile=profile, last_handshake="2026-09-15T11:59:00+05:00")


async def test_a_device_without_a_profile_on_the_air_is_a_device_and_not_a_profile(sockdir):
    async with stand(sockdir) as s:
        s.traffic.reset("online").answer("online", [_online(7, None)])
        alone = await s.main()
        s.traffic.reset("online").answer("online", [_online(7, None), _online(3, PROFILE)])
        beside = await s.main()
    assert _online_line(alone).endswith(f">{words.online_value(0, 1)}</a>"), \
        "устройство без профиля добавило главной профиль"
    assert words.online_value(1, 1) not in _online_line(alone)
    assert _online_line(beside).endswith(f">{words.online_value(1, 2)}</a>")


def _online_line(text: str) -> str:
    """Строка счётчика «на связи» целиком: значение сверяется до конца, а не подстрокой."""
    return next(line for line in text.splitlines() if "📶" in line)


async def test_the_move_line_carries_the_gateways_of_the_composition(sockdir):
    async with stand(sockdir) as s:
        s.migration.reset("state").answer("state", MigrationState(stage="running", window=IfName("awg1")))
        s.migration.reset("progress").answer("progress", Progress(profiles_done=1, profiles_total=2, devices_done=1,
                                                                   devices_total=2, gateways_done=0,
                                                                   gateways_total=1, moved=0, complete=False))
        text = await s.main()
    assert words.migration_line((1, 2, 1, 2, 0, 1), USER) in text
