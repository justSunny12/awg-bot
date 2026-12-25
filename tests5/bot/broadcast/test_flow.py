"""«📢 Объявление» над подставным агентом: отметки, шаги черновика, рассылка.

Адресаты — владельцы без администратора и держателей; «Продолжить» без отмеченных — отказ; с продлением — только
предъявившие. Черновик переживает «Отмена» и «изменить»: отметки, текст и дни целы, спрашивается только то, чего нет.
Начисление дней — одно действие на всех, до рассылки и под ключом нажатия; двойное нажатие
«📢 Отправить» — одно начисление и одна рассылка; `timeout` начисления — рассылки нет, черновик закрыт; прочий отказ —
черновик жив, повтор проходит. Адрес «не узнать» и заблокированный чат — в отчёте недоставленными. Та же выборка
второй раз за `COOLDOWN_S` — отказ, черновик жив. Предел подписи с шапкой продления — в пределах Telegram.

Цена ошибки: подарок дней дважды или без объявления; объявление уходит не тем; отчёт врёт «доставлено»; набранное
пропадает от одного «Отмена».
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone

import pytest

from awgbot.agent.subscription.model import DaysAdded
from awgbot.bot import dialog
from awgbot.bot.broadcast import memo, wizard
from awgbot.bot.callbacks import BroadcastCB, PageCB, PresetCB
from awgbot.bot.keyboards.broadcast import targets as kb
from awgbot.bot.states import Broadcast
from awgbot.proto.types import Page
from awgbot.render import chat
from awgbot.render.broadcast import announcement as notice
from awgbot.render.broadcast import days as days_words
from awgbot.render.broadcast import draft as draft_words
from awgbot.render.broadcast import send as send_words
from awgbot.render.broadcast import targets as target_words
from awgbot.render.clock import Clock
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import _u16, fail
from tests5.bot._entry import entry
from tests5.bot.broadcast._stand import (BR, FOREVER, KS, MAIN, MID, PT, WHO, _profile, answers, chat_of, dispatcher, fsm,
                                         gone, live, plan, press, say, section, shown, stale_said, to)

PICK = BroadcastCB(action="pick")
NEXT = BroadcastCB(action="next")
SEND = BroadcastCB(action="send")
EXT = BroadcastCB(action="ext")
BACK = BroadcastCB(action="targets")
WEEK = PresetCB(kind="bc_days", val=7)


def tgl(n: int) -> BroadcastCB:
    return BroadcastCB(action="tgl", ref=n)


async def ready(s, dp, *picked: int, ext: bool = False, text: str = "Привет") -> None:
    """Черновик на проверке (без `text` — на шаге текста)."""
    at = await live(s)
    await press(s, dp, PICK, at)
    if ext:
        await press(s, dp, EXT, at)
    for n in picked:
        await press(s, dp, tgl(n), at)
    await press(s, dp, NEXT, at)
    if ext:
        await press(s, dp, WEEK, at)
    if text:
        await say(s, dp, text)


# ── отметки ──────────────────────────────────────────────────────────────────

async def test_the_targets_are_the_owners_without_the_admin_and_the_holders(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        assert [int(n) for n in re.findall(r'data="bc:tgl:(\d+)"', shown(s)[-1])] == [BR, KS, PT, FOREVER]


async def test_nobody_to_announce_to_leaves_the_main_with_a_toast(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.users.reset("list").answer("list", Page(items=(_profile(2, "Admin", admin_=True),), next=None))
        dp = dispatcher(s)
        await press(s, dp, PICK)
        assert answers(s)[-1] == (target_words.NO_PROFILES, False) and shown(s)[-1] == MAIN
        assert dialog.KEY not in await fsm(s, dp).get_data()


@pytest.mark.parametrize(("picked", "said"), [((), target_words.NO_TARGETS), ((PT,), notice.NOBODY)], ids=["none", "pending-only"])
async def test_next_without_anyone_to_get_it_refuses(sockdir, picked, said):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        for n in picked:
            await press(s, dp, tgl(n))
        await press(s, dp, NEXT)
        assert answers(s)[-1] == (said, True) and await fsm(s, dp).get_state() == Broadcast.targets.state


async def test_extension_with_only_unlimited_marked_refuses(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        await press(s, dp, EXT)
        await press(s, dp, tgl(FOREVER))
        await press(s, dp, NEXT)
        assert answers(s)[-1] == (target_words.ALL_UNLIMITED, True)


async def test_extension_drops_the_pending_profile_from_the_marks(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        await press(s, dp, BroadcastCB(action="all"))
        await press(s, dp, EXT)
        assert set((await fsm(s, dp).get_data())[memo.PICKED]) == {BR, KS, FOREVER}


async def test_the_dates_are_read_only_for_the_page(sockdir):
    many = tuple(_profile(100 + i, f"П{i:02d}") for i in range(25))
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.users.reset("list").answer("list", Page(items=many, next=None))
        dp = dispatcher(s)
        await press(s, dp, PICK)
        await press(s, dp, EXT)
        await press(s, dp, PageCB(screen=kb.SCREEN, ref=0, page=2, back=BACK.pack()))
        assert [len(c["profiles"]) for c in fakes.sub.calls_of("list")] == [10, 5]
        assert (await fsm(s, dp).get_data())[memo.EXT] is True, "листание не трогает черновик"


async def test_a_button_without_the_draft_is_stale(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, tgl(KS))
        assert stale_said(s)


@pytest.mark.parametrize("ref", [0, 1])
async def test_the_former_mode_button_opens_the_targets_anew(sockdir, ref):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, BroadcastCB(action="mode", ref=ref))
        assert (await fsm(s, dp).get_data())[memo.EXT] is bool(ref) and not stale_said(s)


# ── шаги черновика ───────────────────────────────────────────────────────────

async def test_cancel_keeps_the_marks_and_the_text_and_the_next_goes_right_to_the_check(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        check = shown(s)[-1]
        await press(s, dp, BACK)
        assert target_words.entry(True, "Ксюша") in shown(s)[-1] and rich.HR not in shown(s)[-1]
        await press(s, dp, NEXT)
        assert shown(s)[-1] == check


async def test_changing_the_days_keeps_the_text(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        await press(s, dp, BroadcastCB(action="days"))
        await press(s, dp, PresetCB(kind="bc_days", val=3))
        assert "Привет" in shown(s)[-1] and "на 3 дня" in shown(s)[-1]
        await press(s, dp, SEND)
        assert fakes.sub.calls_of("days_add") == [{"profiles": [KS], "days": 3}]


async def test_the_number_of_days_is_asked_again_with_the_reason_and_then_taken(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, PICK)
        await press(s, dp, EXT)
        await press(s, dp, tgl(KS))
        await press(s, dp, NEXT)
        await press(s, dp, PresetCB(kind="bc_days", val=-1))
        await say(s, dp, "400")
        bad = s._mid
        assert rich.para(fail(days_words.bad(memo.DAYS_MAX))) in shown(s)[-1] and bad in gone(s)
        await say(s, dp, "10")
        assert (await fsm(s, dp).get_data())[memo.DAYS] == 10 and await fsm(s, dp).get_state() == Broadcast.text.state
        assert await live(s) == MID and MID not in gone(s), "шаги идут в одном сообщении"


async def test_an_empty_message_is_asked_again_and_leaves(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, text="   ")
        assert rich.para(fail(draft_words.EMPTY)) in shown(s)[-1] and s._mid in gone(s)


async def test_the_draft_screens_after_the_marks_do_not_read_the_list_again(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True, text="")
        before = len(fakes.users.calls_of("list"))
        await say(s, dp, "Привет")
        await press(s, dp, BroadcastCB(action="text"))
        await say(s, dp, "ещё")
        assert len(fakes.users.calls_of("list")) == before


async def test_a_refused_read_of_the_next_step_leaves_the_present_one_working(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        await press(s, dp, BroadcastCB(action="days"))
        fakes.people.reset("recipients").refuse("recipients", "timeout")
        await press(s, dp, WEEK)
        assert answers(s)[-1][1] is True
        fakes.people.reset("recipients").answer_with("recipients", lambda profiles, owners_only=False: [])
        await press(s, dp, WEEK)
        assert not stale_said(s) and answers(s)[-1] == (fail(notice.NOBODY), True)


# ── отправка ─────────────────────────────────────────────────────────────────

async def test_extension_adds_days_once_before_any_delivery_and_by_the_chat_person(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        s.tg.sent.clear()
        keys = len(s.agent.keys)
        await press(s, dp, SEND)
        assert fakes.sub.calls_of("days_add") == [{"profiles": [KS], "days": 7}]
        assert len(s.agent.keys) == keys + 1, "одно действие на нажатие"
        assert [a for op, a in s.agent.actors if op == "subscription.days_add"] == [WHO.actor]
        sent = to(s, chat_of(10 * KS))
        assert len(sent) == 1 and notice.header((await s.gate._marks("admin"))["clock"], 7, plan(KS, 7)) in sent[0].text


async def test_a_double_press_of_send_adds_and_delivers_once(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        await asyncio.gather(press(s, dp, SEND), press(s, dp, SEND))
        assert len(fakes.sub.calls_of("days_add")) == 1
        assert len(to(s, chat_of(10 * KS))) == 1


async def test_the_menu_becomes_the_main_and_the_progress_below_becomes_the_report(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        s.tg.sent.clear()
        await press(s, dp, SEND)
        main, going, report = shown(s)
        assert main == MAIN and await live(s) == MID and answers(s)[-1] == (send_words.SENDING_TOAST, False)
        assert going == send_words.sending(None, send_words.kept("Привет"))
        assert report.startswith("<p>✅ ") and report.endswith(send_words.kept("Привет"))
        assert dialog.KEY not in await fsm(s, dp).get_data()


async def test_a_timeout_of_the_extension_sends_nothing_and_closes_the_draft(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        fakes.sub.reset("days_add").refuse("days_add", "timeout")
        s.tg.sent.clear()
        await press(s, dp, SEND)
        assert to(s, chat_of(10 * KS)) == []
        assert dialog.KEY not in await fsm(s, dp).get_data()


async def test_a_busy_extension_keeps_the_draft_and_the_retry_goes(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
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
        await ready(s, dp, BR, KS)
        s.tg.sent.clear()
        await press(s, dp, SEND)
        assert to(s, chat_of(10 * BR)) == [], "Боря этому боту не писал: адреса нет"
        owners = [(BR, "Боря"), (KS, "Ксюша")]
        # Борин адрес неизвестен — повтор поможет; держатель бота заблокировал — нет
        want = send_words.report(owners, True, 1, send_words.Missed(guests=1), send_words.Missed([(BR, "Боря")]),
                                 send_words.kept("Привет"))
        assert shown(s)[-1] == want and want.count("<p>") == 3


async def test_the_same_selection_again_at_once_is_refused_and_the_draft_lives(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        await press(s, dp, SEND)
        await ready(s, dp, KS)
        await press(s, dp, SEND)
        assert answers(s)[-1] == (send_words.COOLDOWN, True)
        assert len(to(s, chat_of(10 * KS))) == 1
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{memo.KIND}:0"


def test_the_extension_header_fits_its_reserve():
    """Шапка с годом в обеих датах и трёхзначными днями — не длиннее запаса: подпись предельной длины проходит."""
    clock = Clock(tz=timezone.utc, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    entry_ = plan(KS, 365)
    head = re.sub(r"<[^>]+>", "", notice.header(clock, 365, entry_))
    assert _u16(head) + 2 <= notice.reserve()
    assert notice.limit(True, True) + notice.reserve() == notice.CAPTION_MAX


def test_every_step_ends_with_the_way_back_to_the_marks():
    got = {memo.EXT: True, memo.NAMES: [(KS, "Ксюша")]}
    for step in (wizard.text_step(got), wizard.number_step(got), wizard.days_step(got, [])):
        last = re.findall(r"<tg-button [^>]*>[^<]*</tg-button>", step)[-1]
        assert f'data="{BACK.pack()}"' in last and last.endswith((f">{chat.CANCEL}</tg-button>", f">{chat.NO}</tg-button>"))
