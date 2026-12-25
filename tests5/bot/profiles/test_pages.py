"""Обход страниц списков агента и имя списка у листания: страницы — курсором ответа, по одной, только пока их
просят (обход, который нашёл своё на первой, второй не читает); кнопка листания списка профилей и память
страницы называют список одним именем — нажали вторую страницу, и список рисует её; каждая ручная причина
блокировки договора на профиле — кнопка снятия и строка блокировки на карточке (стенд над собранной ролью).

Цена ошибки: список теряет страницы или читает лишние; листание запоминает страницу под одним именем, а список
читает её под другим — кнопка листания не листает; ручная блокировка одной из причин не видна и не снимается.
"""
from __future__ import annotations

import re
from typing import Any, get_args

import pytest

from awgbot.agent.blocks.model import ManualProfile
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Expiring, GraceState, Sub
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import paging, reads, routers
from awgbot.bot.callbacks import BlockCB, Menu
from awgbot.bot.handlers.admin.profiles import common
from awgbot.proto.types import Moment, Page
from awgbot.render.profiles import card as card_words
from awgbot.render.profiles import roster as words
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.kit.tg import ok

UID, MID = 7, 500
END = Moment("2027-09-15T12:00:00+05:00")


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def _profile(n: int) -> Profile:
    return Profile(id=n, name=f"P{n:02}", kind="owner", service=False, admin=False, state="active", participant=n,
                   device_limit=3, created_at="2026-09-01T12:00:00+05:00")


def _sub(n: int) -> Sub:
    return Sub(profile=n, kind="month", start=Moment("2026-09-15T12:00:00+05:00"), end=END, end_shown=END,
               status="active", left_s=86400, warned=True, grace=GraceState(used=False, debt_s=0, offer_days=0),
               pause=None, pause_balance=0, pause_used=0, can_pause=False, can_resume=False)


def _fetcher(pages: list[Page[int]]) -> tuple[list[int], Any]:
    asked: list[int] = []

    async def fetch(after: int) -> Page[int]:
        asked.append(after)
        return pages[len(asked) - 1]
    return asked, fetch


THREE = [Page(items=(1, 2), next=2), Page(items=(3,), next=3), Page(items=(4,), next=None)]


async def test_pages_go_by_the_cursor_one_by_one_and_the_first_may_come_with_a_batch():
    asked, fetch = _fetcher(THREE)
    got = [x async for page in reads.pages(fetch) for x in page.items]
    assert got == [1, 2, 3, 4] and asked == [0, 2, 3]
    asked, fetch = _fetcher(THREE[1:])
    got = [x async for page in reads.pages(fetch, THREE[0]) for x in page.items]
    assert got == [1, 2, 3, 4] and asked == [2, 3]


async def test_a_walk_left_after_the_first_page_reads_one_page():
    asked, fetch = _fetcher(THREE)
    async for _ in reads.pages(fetch):
        break
    assert asked == [0]


async def _agent(s, profiles: list[Page[Profile]], *, expiring: list[int] = ()) -> list[int]:
    asked: list[int] = []

    def listed(order: str, after: int, limit: int) -> Page[Profile]:
        asked.append(after)
        return profiles[len(asked) - 1]
    s.agent.module("users", _narrow(users_api.Api, "list")).answer_with("list", listed)
    s.agent.module("traffic", _narrow(traffic_api.Api, "online")).answer("online", [])
    s.agent.module("blocks", _narrow(blocks_api.Api, "profiles")).answer("profiles", [])
    s.agent.module("devices", _narrow(devices_api.Api, "all")).answer("all", [])
    s.agent.module("slots", _narrow(slots_api.Api, "list")).answer("list", [])
    s.agent.module("subscription", _narrow(subscription_api.Api, "list", "expiring")).answer(
        "list", [_sub(n) for n in expiring]).answer("expiring", [Expiring(profile=n, left_s=86400) for n in expiring])
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return asked


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


def _html(s) -> str:
    return [m for m in s.tg.sent if m.__api_method__ == "editMessageText"][-1].rich_message.html


def _opened(s) -> list[str]:
    return re.findall(r'data="c:open:(\d+)', _html(s))


async def test_expiring_reads_every_page_to_count_them_all_and_keeps_the_agent_order(sockdir):
    async with entry(sockdir) as s:
        asked = await _agent(s, [Page(items=(_profile(3), _profile(4)), next=4), Page(items=(_profile(5),),
                                                                                       next=None)], expiring=[5, 3])
        await _dp(s).feed_update(s.bot, s.presses(UID, Menu(action="expiring").pack(), mid=MID))
        assert asked == [0, 4]
        assert all(label in _html(s) for label in words.filters(3, 0, 2)) and _opened(s) == ["5", "3"]


async def test_the_pager_of_the_profiles_turns_the_page_the_list_draws(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    page = Page(items=tuple(_profile(n) for n in range(3, 28)), next=None)
    async with entry(sockdir) as s:
        await _agent(s, [page, page])
        dp = _dp(s)
        await dp.feed_update(s.bot, s.presses(UID, Menu(action="clients").pack(), mid=MID))
        first = _opened(s)
        turn = next(d for d in re.findall(r'data="(pg\|[^"]+)', _html(s)) if d.split("|")[3] == "1")
        await dp.feed_update(s.bot, s.presses(UID, turn, mid=MID))
        second = _opened(s)
        assert len(first) == len(second) == paging.ROWS and not set(first) & set(second)


def _buttons(block: str) -> list[str]:
    return [cell.rsplit(" | ", 1)[1] for line in block.splitlines() if line.startswith("  [")
            for cell in line.strip()[1:-1].split("] [")]


@pytest.mark.parametrize("reason", get_args(ManualProfile))
async def test_every_manual_reason_on_the_profile_is_the_unblock_button_and_the_block_line(reason, tmp_path,
                                                                                         monkeypatch, sockdir):
    async def world(w) -> None:
        await WP.people(w)
        await P.block(w, WP.KS, reason, None)

    shot = Shot("adm.cl", "admin", (press(f"c:open:{WP.KS}"),), world, me=ADMIN, ready=(start(""),))
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    assert BlockCB(target="cli", action="menu_unblock", ref=WP.KS).pack() in _buttons(block)
    line = card_words.manual_line(frozenset({reason}), common.MANUAL)
    assert line and line in block
