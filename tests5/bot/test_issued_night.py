"""Ночная уборка выданного (`bot/issued.py`): ключ или код приглашения, под которым больше ничего не нажали.

Цена ошибки: секрет остался в истории чата навсегда (через 48 часов Telegram его боту не удалит); ключ исчез у человека,
который его сейчас копирует; чат остался без кнопок; звук среди ночи.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from awgbot.bot import issued, show
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from tests5.bot._chat import CANT_DELETE, finish, flood, forbidden, network
from tests5.bot._msgs import CHAT, MENU, OTHER, UTC3, Rig

HERE = Place(CHAT)
NIGHT = datetime(2026, 10, 28, 0, 4, tzinfo=UTC3)
FAR = 1 << 40


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.close()


async def given(rig: Rig, at: datetime, chat: int = CHAT) -> int:
    """Выданное с выходом — живое меню чата, как ссылка с главной."""
    rig.tg.date = at
    return int(await rig.run(finish(rig.tg, rig.db, chat, "vpn://DUMMY", MENU, issued=True)))


async def night(rig: Rig, now: datetime = NIGHT) -> tuple[int, list[int]]:
    """(отложено, чаты, получившие главную)."""
    mains: list[int] = []

    async def main(bot, place):
        mains.append(place.chat)
        await show.send_menu_to(bot, rig.db, place, "main", MENU, silent=True)
    return await rig.run(issued.sweep(rig.bot, rig.db, main, now=now, tz=UTC3)), mains


@pytest.mark.parametrize("at, gone", [
    (datetime(2026, 10, 27, 14, 5, tzinfo=UTC3), True),
    (datetime(2026, 10, 27, 23, 0, tzinfo=UTC3), True),
    (datetime(2026, 10, 27, 23, 0, 1, tzinfo=UTC3), False),        # часа к полуночи не провисело — следующей ночью
    (datetime(2026, 10, 28, 0, 3, tzinfo=UTC3), False)])
async def test_the_night_takes_what_hung_for_an_hour_by_midnight(rig, at, gone):
    mid = await given(rig, at)
    later, mains = await night(rig)
    assert rig.tg.has(CHAT, mid) is not gone and later == 0 and mains == ([CHAT] if gone else [])
    assert content.issued(rig.db, FAR) == ([] if gone else [(CHAT, mid)])
    if not gone:
        await night(rig, NIGHT + timedelta(days=1))
        assert not rig.tg.has(CHAT, mid)


async def test_a_restart_by_day_leaves_what_was_issued_today(rig):
    mid = await given(rig, datetime(2026, 10, 28, 9, 0, tzinfo=UTC3))
    await night(rig, datetime(2026, 10, 28, 18, 0, tzinfo=UTC3))
    assert rig.tg.has(CHAT, mid)


def test_midnight_is_of_the_shown_zone_and_the_hour_is_real():
    assert issued.until(datetime(2026, 10, 27, 21, 4, tzinfo=timezone.utc), UTC3) == datetime(2026, 10, 27, 23, 0, tzinfo=UTC3)


async def test_the_chat_left_without_a_menu_gets_the_main_silently(rig):
    await given(rig, datetime(2026, 10, 27, 14, 5, tzinfo=UTC3))
    rig.tg.calls.clear()
    _, mains = await night(rig)
    (sent,) = [m for n, m in rig.tg.calls if n == "sendMessage"]
    assert mains == [CHAT] and sent.disable_notification is True and rig.text(nav.live(rig.db, HERE)) == "main"


async def test_a_key_above_a_guide_step_goes_and_the_step_stays_the_menu(rig):
    rig.tg.date = datetime(2026, 10, 27, 14, 5, tzinfo=UTC3)
    msg = rig.tg.says(CHAT)
    key = await rig.run(show.content_out(msg, rig.db, lambda: msg.answer("vpn://DUMMY"), live=False, issued=True))
    step = await rig.run(show.send_menu_to(rig.bot, rig.db, HERE, "step", MENU))
    _, mains = await night(rig)
    assert not rig.tg.has(CHAT, key.message_id) and nav.live(rig.db, HERE) == step and mains == []


@pytest.mark.parametrize("err", [network, flood(5)])
async def test_a_passing_refusal_leaves_the_key_on_the_books_for_the_retry(rig, err):
    mid = await given(rig, datetime(2026, 10, 27, 14, 5, tzinfo=UTC3))
    rig.tg.refuse("deleteMessage", err, mid=mid)
    assert await night(rig) == (1, []) and content.issued(rig.db, FAR) == [(CHAT, mid)]
    assert await night(rig, NIGHT + timedelta(minutes=20)) == (0, [CHAT]) and not rig.tg.has(CHAT, mid)


async def test_what_telegram_never_deletes_loses_its_buttons_and_leaves_the_books(rig):
    mid = await given(rig, datetime(2026, 10, 25, 14, 5, tzinfo=UTC3))
    rig.tg.refuse("deleteMessage", CANT_DELETE, mid=mid)
    later, mains = await night(rig)
    assert (later, mains) == (0, [CHAT]) and rig.kb(mid) is None and content.issued(rig.db, FAR) == []


async def test_a_closed_chat_gets_no_main_and_the_other_chat_is_done(rig):
    at = datetime(2026, 10, 27, 14, 5, tzinfo=UTC3)
    shut, open_ = await given(rig, at), await given(rig, at, OTHER)
    rig.tg.refuse("deleteMessage", forbidden, mid=shut)
    assert await night(rig) == (0, [OTHER]) and not rig.tg.has(OTHER, open_) and content.issued(rig.db, FAR) == []


async def test_a_main_that_failed_does_not_stop_the_other_chats(rig):
    at = datetime(2026, 10, 27, 14, 5, tzinfo=UTC3)
    a, b = await given(rig, at), await given(rig, at, OTHER)

    async def main(bot, place):
        raise RuntimeError("DUMMY")
    assert await rig.run(issued.sweep(rig.bot, rig.db, main, now=NIGHT, tz=UTC3)) == 0
    assert not rig.tg.has(CHAT, a) and not rig.tg.has(OTHER, b)
