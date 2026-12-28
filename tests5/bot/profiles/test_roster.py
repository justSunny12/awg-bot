"""Три списка профилей администратора («Все», «🟢», «🟡») над подставным агентом: места по видимым записям устройств,
срок подписки в строке, кто в каком списке, устройства на связи и шлюзы блоком, пропавшее между чтениями — без строки,
отказ чтения — без экрана, чужая роль — без чтений.

Цена ошибки: пара переезда занимает в списке два места; профиль на открытой приостановке назван бессрочным; устройство
без владельца или администратор пропали из «🟢»; пустой список при недоступном агенте говорит «никого нет».
"""
from __future__ import annotations

import dataclasses
import re
from typing import Any

import pytest

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.health import api as health_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Expiring, GraceState, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, Online, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, paging, routers
from awgbot.bot.callbacks import Menu
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Page
from awgbot.render import chat
from awgbot.render.profiles import roster as words
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import admin, entry, who
from tests5.kit.tg import ok

UID, MID, ADM, SERVICE = 7, 500, 2, 1
AT = Moment("2026-09-15T12:00:00+05:00")
END = Moment("2027-09-15T12:00:00+05:00")
ZERO = Flow(rx=0, tx=0)
LISTS = ("clients", "online", "expiring")


@pytest.fixture(autouse=True)
def _first_page(monkeypatch) -> None:
    monkeypatch.setattr(paging, "_pages", {})


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def _profile(n: int, **kw: Any) -> Profile:
    return dataclasses.replace(Profile(id=n, name=f"P{n:02}", kind="owner", service=False, admin=n == ADM, state="active",
                                       participant=n, device_limit=3, created_at=AT), **kw)


def _device(n: int, profile: int, **kw: Any) -> Device:
    return dataclasses.replace(Device(
        id=n, profile=profile, holder=None, name=f"D{n:02}", address=f"192.0.2.{n}", iface="awg0", keyed=True,
        gateway=False, foreign=profile == SERVICE, handover=False, pair=None, twin_of=None, visible=True,
        created_at=AT), **kw)


def _sub(n: int, **kw: Any) -> Sub:
    return dataclasses.replace(Sub(
        profile=n, kind="month", start=AT, end=END, end_shown=END, status="active", left_s=20 * 86400, warned=False,
        grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=0, pause_used=0,
        can_pause=False, can_resume=False), **kw)


async def _agent(s: Any, *, people: list[Profile], devices: list[Device] = (), online: list[tuple[int, int | None]] = (),
                 subs: list[Sub] = (), expiring: list[int] = (), gone: set[int] = frozenset()) -> None:
    """`online` — (устройство, профиль); `gone` — профили, удалённые до чтения их расхода."""
    def month(profile: int) -> Usage:
        if profile in gone:
            raise ApiError("failed", {"why": NO_PROFILE})
        return Usage(profile=profile, limit=0, bonus=0, bonus_granted=False, month=ZERO, period=ZERO, rf_month=ZERO, removed=ZERO, removed_gateways=ZERO,
                     resets_at=END)
    s.agent.module("users", _narrow(users_api.Api, "list")).answer("list", Page(items=tuple(people), next=None))
    s.agent.module("traffic", _narrow(traffic_api.Api, "online", "month")).answer(
        "online", [Online(device=d, profile=p, last_handshake=AT) for d, p in online]).answer_with("month", month)
    s.agent.module("blocks", _narrow(blocks_api.Api, "profiles")).answer("profiles", [])
    s.agent.module("subscription", _narrow(subscription_api.Api, "list", "expiring")).answer("list", list(subs)).answer(
        "expiring", [Expiring(profile=n, left_s=86400, end="2026-11-02T12:00:00+05:00") for n in expiring])
    s.agent.module("devices", _narrow(devices_api.Api, "all")).answer("all", list(devices))
    s.agent.module("slots", _narrow(slots_api.Api, "list", "links")).answer("list", []).answer("links", [])
    s.agent.module("health", _narrow(health_api.Api, "resources")).answer("resources", None)
    await _restart(s)


async def _restart(s: Any) -> None:
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))


async def _open(s: Any, which: str) -> str:
    dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)
    await dp.feed_update(s.bot, s.presses(UID, Menu(action=which).pack(), mid=MID))
    return [m for m in s.tg.sent if m.__api_method__ == "editMessageText"][-1].rich_message.html


def _row(html: str, name: str) -> list[str]:
    """Ячейки строки таблицы, в которой стоит дверь `name`, без разметки."""
    found = [r for r in re.findall(r"<tr>(.*?)</tr>", html) if f"{name}</tg-button>" in r]
    assert len(found) == 1, (name, html)
    return [re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", found[0])]


async def test_seats_count_a_moving_pair_once_and_terms_are_told_by_the_agent(sockdir):
    people = [_profile(ADM), _profile(3), _profile(4, device_limit=0), _profile(5), _profile(6)]
    devices = [_device(1, 3, pair=2), _device(2, 3, pair=1, twin_of=1, visible=False), _device(3, 3), _device(4, ADM)]
    subs = [_sub(3), _sub(4, kind=None, start=None, end=None, end_shown=None, left_s=0),
            _sub(5, end=None), _sub(6, status="expired", left_s=0)]              # 5 — открытая приостановка
    async with entry(sockdir, admin(UID)) as s:
        await _agent(s, people=people, devices=devices, subs=subs, expiring=[5])
        html = await _open(s, "clients")
    assert _row(html, "P03")[1:] == [words.seats(2, 3), "20 дн."]
    assert _row(html, "P04")[1:] == [words.seats(0, 0), words.FOREVER]
    assert _row(html, "P05")[2] == f"{words.SOON} 20 дн."
    assert _row(html, "P06")[0].startswith("⛔") and _row(html, "P06")[2] == words.EXPIRED
    assert "P02" not in html and words.filters(4, 0, 1)[0] in html


async def test_online_shows_the_admin_and_a_device_without_an_owner_and_drops_the_gone(sockdir):
    people = [_profile(ADM), _profile(3), _profile(4), _profile(5)]
    devices = [_device(1, 3), _device(2, SERVICE), _device(3, ADM), _device(6, 5)]
    async with entry(sockdir, admin(UID)) as s:
        # устройство 4 удалено между чтениями; профиль 5 — до чтения расхода
        await _agent(s, people=people, devices=devices, gone={5},
                     online=[(1, 3), (2, None), (3, ADM), (4, 3), (6, 5)])
        html = await _open(s, "online")
    table = html.partition("<details")[0]
    assert re.findall(r">🟢 (P\d+)</tg-button>", table) == ["P02", "P03"]
    assert 'data="m:devices">🟢 P02' in table and 'data="c:open:3">🟢 P03' in table
    assert re.findall(r'data="go:dev-(\d+)"', html) == ["2", "1", "3", "6"]         # без владельца — первым
    assert _row(html, "D02")[1].startswith(words.NO_OWNER) and _row(html, "D01")[1].startswith("P03")


async def test_only_devices_without_an_owner_online_is_not_nobody(sockdir):
    async with entry(sockdir, admin(UID)) as s:
        await _agent(s, people=[_profile(3)], devices=[_device(2, SERVICE)], online=[(2, None)])
        html = await _open(s, "online")
    assert words.NOBODY_ONLINE not in html and 'data="go:dev-2"' in html


async def test_devices_without_an_owner_come_first_when_the_fold_has_no_room_for_all(sockdir):
    devices = [_device(n, 3) for n in range(10, 50)] + [_device(60, SERVICE)]
    async with entry(sockdir, admin(UID)) as s:
        await _agent(s, people=[_profile(3)], devices=devices, online=[(int(d.id), 3 if d.profile == 3 else None) for d in devices])
        html = await _open(s, "online")
    shown = re.findall(r'data="go:dev-(\d+)"', html)
    assert shown[0] == "60" and f"<td>ещё {41 - len(shown)}</td>" in html and 8 <= len(shown) < 41


@pytest.mark.parametrize("which,said", [
    ("clients", words.EMPTY), ("online", words.NOBODY_ONLINE), ("expiring", words.NONE_EXPIRING)])
async def test_an_empty_list_is_said_and_offers_a_new_profile(sockdir, which, said):
    async with entry(sockdir, admin(UID)) as s:
        await _agent(s, people=[_profile(ADM)])
        html = await _open(s, which)
    assert said in html and "<table" not in html and Menu(action="add_client").pack() in html
    assert (words.filters(0, 0, 0)[0] in html) is (which != "clients")          # профилей нет — отбирать не из чего
    assert ("обновлено" in html) is (which == "online")


@pytest.mark.parametrize("which", LISTS)
async def test_the_list_on_screen_is_marked_and_the_others_are_a_press_away(sockdir, which):
    async with entry(sockdir, admin(UID)) as s:
        await _agent(s, people=[_profile(3)], devices=[_device(1, 3)], online=[(1, 3)], subs=[_sub(3)], expiring=[3])
        html = await _open(s, which)
    row = re.findall(r"<tg-button-row>(.*?)</tg-button-row>", html)[0]
    shown = re.findall(r'data="m:(\w+)">([^<]+)<', row)
    assert shown == [(w, words.picked(label) if w == which else label) for w, label in zip(LISTS, words.filters(1, 1, 1))]


@pytest.mark.parametrize("which", LISTS)
async def test_a_refused_read_shows_no_empty_list(sockdir, which):
    async with entry(sockdir, admin(UID)) as s:
        await _agent(s, people=[_profile(3)])
        fakes = {name: found for name, _, found in s.agent._modules}
        fakes["devices"].reset("all").refuse("all", "unavailable", {"why": "closed"})
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)
        await dp.feed_update(s.bot, s.presses(UID, Menu(action=which).pack(), mid=MID))
        assert not [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"] == [errors.toast("agent")]


@pytest.mark.parametrize("which", LISTS)
async def test_a_press_by_a_client_is_a_stale_button_without_reads(sockdir, which):
    async with entry(sockdir, who(UID, "user")) as s:
        s.tg.on("editMessageReplyMarkup", ok(True))
        await _agent(s, people=[_profile(3)])
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)
        await dp.feed_update(s.bot, s.presses(UID, Menu(action=which).pack(), mid=MID))
        assert "devices.all" not in [op for op, _ in s.agent.actors]
        assert chat.STALE_MENU in [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
