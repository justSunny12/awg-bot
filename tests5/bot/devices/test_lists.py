"""Списки устройств администратора над подставным агентом: свои устройства больше двух сотен читаются всеми
страницами по курсору ответа и листаются до последней; «➕ Устройство» — только пока у профиля есть место;
порядок — заведения, шлюзы вверху и дверью в свою карточку; «📦 Без владельца» — порядком агента, «✳️» у пира без ключа; профиля нет у
устройств профиля — одна всплывашка и ни одного экрана; экраны администратора чужой роли реестр не собирает;
«📱 Мои устройства» (главная и кнопка прежнего образца) и устройства профиля сбрасывают открытый диалог: на них уходят
и с карточки, под которой открыт ввод; «📦 Без владельца» — нет.

Цена ошибки: устройства после двухсотого пропадают; кнопка добавления ведёт в отказ «мест нет»; после перевода
часов порядок устройств расходится с прежней версией; пропавший профиль роняет экран вместо всплывашки; «✖️ Отмена»
пользователя собирает экран администратора; брошенный ввод перехватывает следующее сообщение после ухода в свои
устройства.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from typing import Any

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Seat
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import paging, routers, screens
from awgbot.bot.callbacks import AdminSelfCB, ClientCB, Menu
from awgbot.bot.handlers.admin.devices import common, mine, unassigned  # noqa: F401 — виды реестра
from awgbot.bot.keyboards.devices.terms import FROM_LIST
from awgbot.proto.types import Moment, Page
from awgbot.render.devices import creation
from awgbot.render.devices import unassigned as unassigned_words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot.profiles import _card
from tests5.bot._entry import admin, entry
from tests5.kit.tg import ok

UID, MID, ADM, KS = 7, 500, 2, 3
T0 = datetime.fromisoformat("2026-09-01T12:00:00+05:00")


def _device(n: int, *, at: int | None = None, gateway: bool = False, keyed: bool = True, name: str | None = None,
            owner: int = ADM) -> Device:
    """Устройство `n`, заведённое через `at` минут после начала (по умолчанию — через `n`)."""
    return Device(id=n, profile=owner, holder=None, name=f"D{n:03}" if name is None else name,
                  address=f"192.0.2.{n % 250 + 1}", iface="awg0", keyed=keyed, gateway=gateway, foreign=False,
                  handover=False, pair=None, twin_of=None, visible=True,
                  created_at=Moment((T0 + timedelta(minutes=n if at is None else at)).isoformat()))


def _slot(n: int, *, device: int, name: str) -> Slot:
    return Slot(id=n, device=device, name=name, label="", link=f"awg-gw{n}", lan_mode=False, lan_subnets=[], replacing=False,
                usable=True, created_at=Moment(T0.isoformat()))


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


async def _agent(s, pages: list[Page[Device]], *, seat: Seat | None = None,
                 alien: list[Device] = (), slots: list[Slot] = ()) -> list[int]:
    """Подставной агент: страницы `devices.list` по очереди, курсоры чтений — в ответе."""
    asked: list[int] = []

    def listed(profile: int, after: int, limit: int) -> Page[Device]:
        asked.append(after)
        return next(p for p, start in zip(pages, [0] + [int(p.next or 0) for p in pages]) if start == after)
    s.agent.module("devices", _narrow(devices_api.Api, "seats", "list", "lent", "unassigned")).answer(
        "seats", seat or Seat(profile=ADM, used=0, limit=0, free=True)).answer_with("list", listed).answer(
        "lent", []).answer("unassigned", list(alien))
    s.agent.module("slots", _narrow(slots_api.Api, "list")).answer("list", list(slots))
    s.agent.module("users", _narrow(users_api.Api, "get")).answer("get", Profile(
        id=KS, name="P03", kind="owner", service=False, admin=False, state="active", participant=KS, device_limit=3,
        created_at=Moment(T0.isoformat())))
    s.agent.module("traffic", _narrow(traffic_api.Api, "of_devices")).answer("of_devices", [])
    s.agent.module("blocks", _narrow(blocks_api.Api, "devices")).answer("devices", [])
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return asked


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


def _html(s) -> str:
    return _card.bodies(s)[-1]


def _opened(s) -> list[int]:
    return [int(d.split(":")[2]) for d in _card.datas(_html(s)) if d.startswith("d:open:")]


def _me() -> Any:
    return dataclasses.replace(admin(UID), profile=ADM)


async def test_a_list_over_two_hundred_reads_every_page_by_the_cursor_and_turns_to_the_last(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    pages = [Page(items=tuple(_device(n) for n in range(1, 201)), next=200),
             Page(items=tuple(_device(n) for n in range(201, 251)), next=None)]
    async with entry(sockdir, _me()) as s:
        asked = await _agent(s, pages)
        dp = _dp(s)
        await dp.feed_update(s.bot, s.presses(UID, Menu(action="devices").pack(), mid=MID))
        assert asked == [0, 200]
        first = _opened(s)
        await dp.feed_update(s.bot, s.presses(UID, "pg|devices|0|31|m:devices", mid=MID))
        assert asked == [0, 200, 0, 200]
        assert first == list(range(1, 11)) and _opened(s) == list(range(241, 251))


@pytest.mark.parametrize("free", [True, False])
async def test_the_add_button_is_there_only_while_a_seat_is_free(sockdir, free):
    """Мест нет — вместо кнопки строка, сколько удалить."""
    async with entry(sockdir, _me()) as s:
        await _agent(s, [Page(items=(_device(1),), next=None)],
                     seat=Seat(profile=ADM, used=1, limit=0 if free else 1, free=free))
        await _dp(s).feed_update(s.bot, s.presses(UID, AdminSelfCB(action="devices").pack(), mid=MID))
        assert (AdminSelfCB(action=FROM_LIST).pack() in _card.datas(_html(s))) is free
        assert (rich.para(creation.full(1, 1)) in _html(s)) is not free


async def test_the_gateways_come_from_the_slots_first_and_the_rest_in_creation_order(sockdir):
    """Устройство шлюза — одной строкой, дверью в карточку шлюза, а не устройства. Номера — по возрастанию, как отдаёт
    договор; заведены — в обратном порядке (часы переводили назад)."""
    listed = (_device(1, at=30), _device(2, at=20), _device(3, at=25, gateway=True), _device(4, at=10),
              _device(5, at=10))
    async with entry(sockdir, _me()) as s:
        await _agent(s, [Page(items=listed, next=None)], slots=[_slot(6, device=3, name="D003")])
        await _dp(s).feed_update(s.bot, s.presses(UID, Menu(action="devices").pack(), mid=MID))
        assert _opened(s) == [4, 5, 2, 1]
        doors = [d for d in _card.datas(_html(s)) if d.startswith(("d:open:", "go:gw-"))]
        assert doors[0] == "go:gw-6" and _html(s).count("D003") == 1


async def test_unassigned_keeps_the_agent_order_and_marks_a_peer_without_a_key(sockdir):
    alien = [_device(9, owner=1, keyed=True), _device(4, owner=1, keyed=False, name="")]
    async with entry(sockdir) as s:
        await _agent(s, [], alien=alien)
        await _dp(s).feed_update(s.bot, s.presses(UID, Menu(action="unassigned").pack(), mid=MID))
        html = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"][-1].rich_message.html
        assert rich.table([(rich.word(unassigned_words.entry(d.name, d.address, keyed=d.keyed), f"d:open:{d.id}"),
                            unassigned_words.address(d.address)) for d in alien]) in html
        assert unassigned_words.entry("", "192.0.2.5", keyed=False) != unassigned_words.entry("", "192.0.2.5",
                                                                                               keyed=True)


async def test_a_gone_profile_is_one_toast_and_no_screen(sockdir):
    async with entry(sockdir) as s:
        for module, api, ops in (("users", users_api.Api, ("get",)),
                                 ("devices", devices_api.Api, ("seats", "list", "lent")),
                                 ("traffic", traffic_api.Api, ("of_devices",)), ("blocks", blocks_api.Api, ("devices",))):
            fake = s.agent.module(module, _narrow(api, *ops))
            for op in ops:
                fake.refuse(op, "failed", {"why": NO_PROFILE})
        old = s.link.held()
        await s.agent.stop()
        await s.agent.start()
        await until(lambda: s.link.held() not in (None, old))
        await _dp(s).feed_update(s.bot, s.presses(UID, ClientCB(action="devices", client_id=KS).pack(),
                                                               mid=MID))
        assert [(m.__api_method__, m.text, m.show_alert) for m in s.tg.sent] == [
            ("answerCallbackQuery", toast_cap(common.PROFILE_GONE[NO_PROFILE]), True)]
        assert s.agent.keys == []


@pytest.mark.broken_screen
@pytest.mark.parametrize("kind", [common.MINE, common.UNASSIGNED])
async def test_the_admin_list_screens_are_not_built_for_another_role(kind):
    assert await screens.render(kind, 0, {"role": "client"}) is None


@pytest.mark.parametrize("data", [Menu(action="devices").pack(), AdminSelfCB(action="devices").pack(),
                                  ClientCB(action="devices", client_id=KS).pack(), Menu(action="unassigned").pack()])
async def test_every_list_of_devices_drops_an_open_dialog(sockdir, monkeypatch, data):
    _card.install(monkeypatch)                  # «Устройства» профиля читает то же, что карточка: здесь — заглушкой
    async with entry(sockdir, _me()) as s:
        await _agent(s, [Page(items=(_device(1),), next=None)])
        dp = _dp(s)
        state = FSMContext(dp.storage, StorageKey(bot_id=s.bot.id, chat_id=UID, user_id=UID))
        await state.set_state("EditName:value")
        await dp.feed_update(s.bot, s.presses(UID, data, mid=MID))
        assert [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert await state.get_state() is None, "присланное позже переименовало бы устройство, с карточки которого ушли"
