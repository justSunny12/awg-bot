"""«📢 Объявление» над подставным агентом: адресаты, дни, черновик, рассылка.

Адресаты — владельцы без администратора и держателей; «Далее» без отмеченных — отказ; с продлением — только
предъявившие. Начисление дней — одно действие на всех, до рассылки и под ключом нажатия; двойное нажатие
«📢 Отправить» — одно начисление и одна рассылка; `timeout` начисления — рассылки нет, черновик закрыт; прочий отказ —
черновик жив, повтор проходит. Адрес «не узнать» и заблокированный чат — в отчёте недоставленными. Та же выборка
второй раз за `COOLDOWN_S` — отказ, черновик жив. Предел подписи с шапкой продления — в пределах Telegram.

Цена ошибки: подарок дней дважды или без объявления; объявление уходит не тем; отчёт врёт «доставлено».
"""
from __future__ import annotations

import asyncio
import re

from awgbot.agent.subscription.model import DaysAdded
from awgbot.bot import dialog, links
from awgbot.bot.callbacks import BroadcastCB, PresetCB
from awgbot.bot.handlers.admin.broadcast import common
from awgbot.render.broadcast import announcement as notice
from awgbot.render.broadcast import send as send_words
from awgbot.render.broadcast import targets as target_words
from awgbot.render.textfmt.atoms import _u16
from tests5.bot._entry import entry
from tests5.bot.broadcast._stand import (BR, FOREVER, KS, MID, WHO, answers, calls, chat_of, dispatcher, fsm, plan,
                                         press, say, section, stale_said, to)

PICK = BroadcastCB(action="pick")
NEXT = BroadcastCB(action="next")
SEND = BroadcastCB(action="send")


def tgl(n: int) -> BroadcastCB:
    return BroadcastCB(action="tgl", ref=n)


async def _ready(s, dp, *picked: int, ext: bool = False, text: str = "Привет") -> None:
    await press(s, dp, PICK)
    if ext:
        await press(s, dp, BroadcastCB(action="ext"))
    for n in picked:
        await press(s, dp, tgl(n))
    await press(s, dp, NEXT)
    if ext:
        await press(s, dp, PresetCB(kind="bc_days", val=7))
    await say(s, dp, text)


async def test_the_targets_are_the_owners_without_the_admin_and_the_holders(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        kb = calls(s, "editMessageText")[-1].reply_markup.inline_keyboard
        refs = [BroadcastCB.unpack(r[0].callback_data).ref for r in kb[2:-1]]
        assert refs == [BR, KS, 5, FOREVER]


async def test_next_without_a_mark_refuses(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        await press(s, dp, NEXT)
        assert answers(s)[-1] == (target_words.NO_TARGETS, True)


async def test_extension_with_only_unlimited_marked_refuses(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        await press(s, dp, BroadcastCB(action="ext"))
        await press(s, dp, tgl(FOREVER))
        await press(s, dp, NEXT)
        assert answers(s)[-1] == (target_words.ALL_UNLIMITED, True)


async def test_extension_drops_the_pending_profile_from_the_marks(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        await press(s, dp, BroadcastCB(action="all"))
        await press(s, dp, BroadcastCB(action="ext"))
        assert set((await fsm(s, dp).get_data())[common.PICKED]) == {BR, KS, FOREVER}


async def test_a_button_without_the_draft_is_stale(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, tgl(KS))
        assert stale_said(s)


async def test_extension_adds_days_once_before_any_delivery_and_by_the_chat_person(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, ext=True)
        s.tg.sent.clear()
        keys = len(s.agent.keys)
        await press(s, dp, SEND)
        assert fakes.sub.calls_of("days_add") == [{"profiles": [KS], "days": 7}]
        assert len(s.agent.keys) == keys + 1, "одно действие на нажатие"
        assert [a for op, a in s.agent.actors if op == "subscription.days_add"] == [WHO.actor]
        sent = to(s, chat_of(10 * KS))
        assert len(sent) == 1 and notice.header(await s.gate._clock(), 7, plan(KS, 7)) in sent[0].text


async def test_a_double_press_of_send_adds_and_delivers_once(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, ext=True)
        await asyncio.gather(press(s, dp, SEND), press(s, dp, SEND))
        assert len(fakes.sub.calls_of("days_add")) == 1
        assert len(to(s, chat_of(10 * KS))) == 1


async def test_a_timeout_of_the_extension_sends_nothing_and_closes_the_draft(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, ext=True)
        fakes.sub.reset("days_add").refuse("days_add", "timeout")
        s.tg.sent.clear()
        await press(s, dp, SEND)
        assert to(s, chat_of(10 * KS)) == []
        assert dialog.KEY not in await fsm(s, dp).get_data()


async def test_a_busy_extension_keeps_the_draft_and_the_retry_goes(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, ext=True)
        fakes.sub.reset("days_add").refuse("days_add", "busy")
        await press(s, dp, SEND)
        assert to(s, chat_of(10 * KS)) == []
        fakes.sub.reset("days_add").answer_with("days_add", lambda profiles, days: DaysAdded(
            plan=[plan(p, days) for p in profiles]))
        await press(s, dp, SEND)
        assert len(to(s, chat_of(10 * KS))) == 1


async def test_unknown_address_and_blocked_chat_are_reported_undelivered(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s, blocked=frozenset({chat_of(60)}))
        dp = dispatcher(s)
        await _ready(s, dp, BR, KS)
        s.tg.sent.clear()
        await press(s, dp, SEND)
        assert to(s, chat_of(10 * BR)) == [], "Боря этому боту не писал: адреса нет"
        report = [m.text for m in calls(s, "sendMessage") if int(m.chat_id) == 7 and "✅" in m.text][0]
        owners = [(BR, "Боря"), (KS, "Ксюша")]
        # недоставленных двое (Боря и держатель), поимённо — Боря, держатель — хвостом снимка
        param = re.search(r"start=(list-snap-[a-z0-9]+)-n", report)
        assert param is not None
        tail = send_words.tail(1, "alpha_bot", param.group(1))
        assert report == links.mark_new(send_words.report(owners, True, 1, [(BR, "Боря")], 1, "alpha_bot",
                                                          failed_more=tail))


async def test_the_same_selection_again_at_once_is_refused_and_the_draft_lives(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS)
        await press(s, dp, SEND)
        await _ready(s, dp, KS)
        await press(s, dp, SEND)
        assert answers(s)[-1] == (send_words.COOLDOWN, True)
        assert len(to(s, chat_of(10 * KS))) == 1
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{common.KIND}:0"


async def test_an_empty_message_is_asked_again(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        await press(s, dp, tgl(KS))
        await press(s, dp, NEXT)
        await say(s, dp, "   ")
        from awgbot.render.broadcast import draft as words
        assert calls(s, "sendMessage")[-1].text == words.EMPTY


def test_the_extension_header_fits_its_reserve():
    """Шапка с годом в обеих датах и трёхзначными днями — не длиннее запаса: подпись предельной длины проходит."""
    from datetime import datetime, timezone
    from awgbot.render.clock import Clock
    clock = Clock(tz=timezone.utc, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    entry_ = plan(KS, 365)
    import re
    head = re.sub(r"<[^>]+>", "", notice.header(clock, 365, entry_))
    assert _u16(head) + 2 <= notice.reserve()
    assert notice.limit(True, True) + notice.reserve() == notice.CAPTION_MAX
    assert MID
