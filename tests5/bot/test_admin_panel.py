"""Главная администратора (`bot/handlers/admin/panel.render`) над подставным агентом: кто несёт трафик и жив ли
резерв — чтения `routing.active`, `routing.slots`, `slots.list`, `slots.links` в той же пачке, что прочие; имена
шлюзов — из перечня слотов, резерв «недоступен» и «мёртв» — одно состояние; отказ любого из них — как у прочих чтений
пачки; доступ, которого администратор не видит, блока не даёт и при шлюзах. Истекающие — вторым заходом и только когда
они есть; у своих устройств выдача — только тем, кому настройки выдаются.

Цена ошибки: главная ходит к агенту лишними запросами, называет шлюз номером вместо имени, по-разному показывает
одинаково не отвечающий резерв или рисуется при отказе чтения без строки шлюзов.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator

import pytest

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import ProfileClosure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.health import api as health_api
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState, Progress
from awgbot.proto.types import IfName, Page
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active, SlotHealth, Subject
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Expiring
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, Online, RfState, Total
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import UpdatesState
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import screens
from awgbot.bot.agent import Link, acting
from awgbot.bot.api import UiPort
from awgbot.bot.callbacks import DeviceCB, GwSlotCB, SetCB
from awgbot.bot.handlers.admin import panel
from awgbot.bot.store import open_store
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.panel import admin as words
from tests5.bot._agent import Agent, sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import BOT_ID, admin
from tests5.kit.tg import Tg

PROFILE = 2
NOW = datetime(2026, 9, 15, 7, tzinfo=timezone.utc)
GW_OPS = {"routing.active", "routing.slots", "slots.list", "slots.links"}


def _slot(n: int, name: str, label: str = "") -> Slot:
    return Slot(id=n, device=10 + n, name=name, label=label, link=f"awg-gw{n}", lan_mode=False,
                lan_subnets=[], replacing=False, usable=True, created_at="2026-09-01T12:00:00+05:00")


def _health(n: int, standing: str) -> SlotHealth:
    return SlotHealth(slot=n, standing=standing, verdict=None, bad_for=0, down_since=None,
                      up_streak=3 if standing == "alive" else 0)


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
        self.subscription = self.agent.module("subscription", subscription_api.Api).answer("expiring", [])
        self.devices = self.agent.module("devices", devices_api.Api).answer("unassigned_count", 0) \
            .answer("list", Page(items=(), next=None))
        self.users = self.agent.module("users", users_api.Api)
        self.blocks = self.agent.module("blocks", blocks_api.Api).answer("profiles", [])
        self.agent.module("updates", updates_api.Api).answer("state", UpdatesState(
            available="", muted=False, checked=None, skipped=[])).answer("run", None)
        self.migration = self.agent.module("migration", migration_api.Api) \
            .answer("state", MigrationState(stage="off")) \
            .answer("progress", Progress(profiles_done=0, profiles_total=0, devices_done=0, devices_total=0,
                                         gateways_done=0, gateways_total=0, moved=0, complete=False))
        self.routing = self.agent.module("routing", routing_api.Api)
        self.slots = self.agent.module("slots", _narrow(slots_api.Api, "list", "links"))
        self.db = open_store(Path(sockdir) / "ui")
        self.port = UiPort(asyncio.get_running_loop(), db=self.db, bot=BOT_ID, sessions=Tg)
        self.link = Link(self.port, path=self.agent.path, pause=(0.01, 0.05), ride=0.3)

    def world(self, state: str, carrying: int | None, health: list[SlotHealth], rows: list[Slot]) -> "Stand":
        self.routing.reset("subject").answer("subject", Subject(profile=PROFILE, state=state, devices=[], lent=[],
                                                                 on=0, total=0))
        self.routing.reset("active").answer("active", Active(slot=carrying, switched_at=None, hold=None))
        self.routing.reset("slots").answer("slots", health)
        self.slots.reset("list").answer("list", rows)
        self.slots.reset("links").answer("links", [])
        return self

    async def main(self) -> str:
        return (await self.parts())[0]

    async def parts(self, *, gateways: bool = False) -> screens.Parts:
        whom = dataclasses.replace(admin(), profile=PROFILE)
        with acting(whom.actor):
            return await panel.render(who=whom, link=self.link, clock=Clock(tz=timezone.utc, now=NOW), gateways=gateways)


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


def _title(text: str, name: str) -> str:
    """Заголовок раскрываемого блока, который начинается с `name`; блока нет — пусто."""
    return next((t for t in re.findall(r"<summary>(.*?)</summary>", text) if t.startswith(name)), "")


def _value(text: str, label: str) -> str:
    """Значение строки таблицы, чья подпись без разметки кончается на `label`; строки нет — пусто."""
    for k, v in re.findall(r'<tr><td>(.*?)</td><td align="right">(.*?)</td></tr>', text):
        if re.sub(r"<[^>]+>", "", k).endswith(label):
            return v
    return ""


async def test_the_reads_go_in_one_batch_and_nobody_expiring_asks_nothing_more(sockdir):
    async with stand(sockdir) as s:
        s.world("up", 1, [_health(1, "alive"), _health(2, "alive")], TWO)
        await s.main()
        asked = [op for op, _actor in s.agent.actors]
        assert GW_OPS <= set(asked) and {"routing.subject", "devices.list"} <= set(asked)
        assert s.agent.batches == [len(asked)]


async def test_names_come_from_the_list_of_slots_and_the_carrying_one_is_not_a_reserve(sockdir):
    async with stand(sockdir) as s:
        s.world("up", 2, [_health(2, "alive"), _health(1, "unknown")], TWO)
        text = await s.main()
        assert _title(text, words.RF_ROW).endswith("🟢 работает · Pi4 (офис) · резерв проверяется")
        assert _value(text, "Pi4 (офис)").startswith("🟢 активен") and "проверка" in _value(text, "NASPi")


@pytest.mark.parametrize("standing", ["unavailable", "dead"])
async def test_an_unavailable_and_a_dead_reserve_are_one_state(sockdir, standing):
    async with stand(sockdir) as s:
        s.world("up", 1, [_health(1, "alive"), _health(2, standing)], TWO)
        text = await s.main()
        assert _title(text, words.RF_ROW).endswith("🟡 работает · NASPi · резерв не отвечает")


async def test_switching_is_one_press_only_when_the_carrying_one_is_down_and_the_reserve_is_alive(sockdir):
    async with stand(sockdir) as s:
        for state, reserve, offered in (("down", "alive", True), ("down", "dead", False), ("up", "alive", False)):
            s.world(state, 1, [_health(1, "dead" if state == "down" else "alive"), _health(2, reserve)], TWO)
            assert (GwSlotCB(action="switch_ask", slot=2, val="l").pack() in await s.main()) is offered, (state, reserve)


async def test_nobody_carrying_lists_every_slot_as_a_reserve(sockdir):
    async with stand(sockdir) as s:
        s.world("down", None, [_health(1, "dead"), _health(2, "alive")], TWO)
        text = await s.main()
        assert "резерв" in _value(text, "NASPi") and "резерв" in _value(text, "Pi4 (офис)")


async def test_the_panel_has_gateways_by_the_data_of_the_press_and_not_by_its_own_count(sockdir):
    """Вкладка — одна на все экраны; доступ развёрнут, а шлюзов нет — она есть."""
    async with stand(sockdir) as s:
        for rows, has in (([], True), ([], False), (TWO, True)):
            s.world("down", None, [], rows)
            _text, markup = await s.parts(gateways=has)
            datas = [b.callback_data for row in markup.inline_keyboard for b in row]
            assert (SetCB(sec="rt").pack() in datas) is has


async def test_a_broken_layer_is_said_on_the_main_with_and_without_slots(sockdir):
    """Самопроверка обвязки не прошла — администратор видит поломку, а не пустое место."""
    async with stand(sockdir) as s:
        for world in ((None, [], []), (1, [_health(1, "alive"), _health(2, "dead")], TWO)):
            s.world("broken", *world)
            assert _title(await s.main(), words.RF_ROW).endswith("🔴 не удалось развернуть")


async def test_access_the_admin_does_not_see_shows_the_same_main_with_and_without_slots(sockdir):
    async with stand(sockdir) as s:
        s.world("off", None, [], [])
        bare = await s.main()
        s.world("off", 1, [_health(1, "alive"), _health(2, "dead")], TWO)
        assert await s.main() == bare
        assert not _title(bare, words.RF_ROW) and words.MY_RF not in bare


@pytest.mark.parametrize("module, op", [("routing", "active"), ("routing", "slots"), ("slots", "list"),
                                        ("slots", "links")])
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
    assert f">{words.online_value(0, 1)}<" in _value(alone, "Онлайн"), "устройство без профиля добавило главной профиль"
    assert _title(alone, words.PROFILES).endswith("онлайн 0")
    assert f">{words.online_value(1, 2)}<" in _value(beside, "Онлайн")


async def test_the_move_line_carries_the_gateways_of_the_composition(sockdir):
    async with stand(sockdir) as s:
        s.migration.reset("state").answer("state", MigrationState(stage="running", window=IfName("awg1")))
        s.migration.reset("progress").answer("progress", Progress(profiles_done=0, profiles_total=0, devices_done=0,
                                                                   devices_total=0, gateways_done=0,
                                                                   gateways_total=1, moved=0, complete=False))
        text = await s.main()
    assert words.migration_facts((0, 0, 0, 0, 0, 1))[0][1] == _value(text, "🚚 Переезд") != ""


# ── истекающие ───────────────────────────────────────────────────────────────
SOON = "2026-11-02T12:00:00+05:00"


def _profile(n: int, name: str) -> Profile:
    return Profile(id=n, name=name, kind="owner", admin=False, service=False, state="active", device_limit=3,
                   participant=None, created_at="2026-09-01T12:00:00+05:00")


async def test_five_of_the_expiring_are_in_sight_and_the_count_is_of_all(sockdir):
    async with stand(sockdir) as s:
        s.subscription.reset("expiring").answer("expiring", [Expiring(profile=n, left_s=3600 * n, end=SOON) for n in range(10, 17)])
        s.users.answer("list", Page(items=tuple([_profile(n, f"Имя{n}") for n in range(10, 17)]), next=None))
        s.blocks.reset("profiles").answer("profiles", [ProfileClosure(profile=11, reasons=["traffic_profile"],
                                                                      shown=["traffic_profile"])])
        text = await s.main()
        assert len(s.agent.batches) == 2
    assert _title(text, words.PROFILES).endswith("🟡 истекают 7")
    assert text.count(f">{words.EXTEND}<") == panel.ROWS and "Имя14" in text and "Имя15" not in text
    assert "⛔ <tg-button" in text.split("Имя10", 1)[1].split("Имя11", 1)[0], "закрытый профиль — без своего значка"


async def test_a_profile_gone_between_the_reads_has_no_row(sockdir):
    async with stand(sockdir) as s:
        s.subscription.reset("expiring").answer("expiring", [Expiring(profile=10, left_s=60, end=SOON), Expiring(profile=11, left_s=90, end=SOON)])
        s.users.answer("list", Page(items=tuple([_profile(11, "Есть")]), next=None))
        text = await s.main()
    assert text.count(f">{words.EXTEND}<") == 1 and "Есть" in text


# ── свои устройства ──────────────────────────────────────────────────────────
def _device(n: int, **kw) -> Device:
    return Device(**{"id": n, "profile": PROFILE, "holder": None, "name": f"Моё{n}", "address": f"10.8.0.{n}",
                     "iface": "awg0", "keyed": True, "gateway": False, "foreign": False, "handover": False, "pair": None,
                     "twin_of": None, "visible": True, "created_at": "2026-09-01T12:00:00+05:00", **kw})


async def test_issue_words_stand_only_at_devices_whose_settings_are_issued(sockdir):
    async with stand(sockdir) as s:
        s.devices.reset("list").answer("list", Page(items=tuple([_device(1), _device(2, gateway=True), _device(3, keyed=False),
                                                           _device(4, holder=9)]), next=None))
        text = await s.main()
    assert _title(text, words.MY_DEVICES).endswith(" · 4")
    assert text.count(f">{words.LINK}<") == 1 and DeviceCB(action="gen_qr", device_id=1).pack() in text
    assert words.ALL_DEVICES in text, "прочие устройства с главной не достать"


async def test_everything_in_sight_needs_no_way_to_the_whole_list(sockdir):
    async with stand(sockdir) as s:
        for n, more in ((panel.ROWS, False), (panel.ROWS + 1, True)):
            s.devices.reset("list").answer("list", Page(items=tuple([_device(i) for i in range(1, n + 1)]), next=None))
            text = await s.main()
            assert (words.ALL_DEVICES in text) is more and text.count(f">{words.LINK}<") == panel.ROWS
