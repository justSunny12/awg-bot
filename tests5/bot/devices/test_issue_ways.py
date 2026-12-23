"""Выдача настроек пользователю и гостю (`bot/devices/issue.py`, `bot/devices/read.py`) — та же, что у администратора,
кнопками раздела: под выдачу идут свои и переданные (гостю — только переданные), в выборе — свои, следом переданные, со
значком по причинам, видимым человеку; чего у человека по ответу входа нет, о том агент не спрашивается; без выхода —
содержимое без кнопок, и раздел узнаёт, что выдача была; чужое устройство — «не найдено», а не «кнопка устарела».

Цена ошибки: гость не получает настройки переданного или видит чужое; ключ, выданный внутри гайда, становится живым
меню и исчезает со следующим шагом; раздел продолжает шаг, когда выдачи не было.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.blocks.model import DeviceClosure
from awgbot.bot import routers, ui
from awgbot.bot.callbacks import FriendCB, Menu
from awgbot.bot.devices import issue
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.proto.frame import MAX_BATCH
from awgbot.render import chat as chat_words
from awgbot.render import device_label
from awgbot.render import issue as issue_words
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.devices._gen import HOLDER, UID, VPN, device, lent, message, person, press, section, sent
from tests5.kit.tg import bad, ok

MENU = FriendCB(action="refresh")
NOTHING = "нечего"
FINISHER = ui.rows(ui.to_menu(MENU))
HERE = Place(UID)


def _way(**kw: Any) -> issue.Way:
    return issue.Way(**{"button": lambda action, n: FriendCB(action=action, device_id=n), "menu": MENU, "nothing": NOTHING,
                        "finisher": FINISHER, **kw})


@pytest.fixture
def probe(monkeypatch):
    """Раздел-проба: `go` — ряд главной, `one:<n>` — одно устройство; ответы ядра — в `got`."""
    ways: list[issue.Way] = [_way()]
    got: list[Any] = []

    async def go(cb: CallbackQuery, state: FSMContext, db: Any, link: Any, who: Any) -> None:
        got.append(await issue.start(cb, db, state, link, who, "gen_link", ways[0]))

    async def one(cb: CallbackQuery, state: FSMContext, db: Any, link: Any) -> None:
        got.append(await issue.one(cb, db, state, link, int(str(cb.data).split(":")[1]), "gen_link", ways[0]))
    real = routers._sections

    def sections() -> list[Router]:
        router = Router(name="probe")
        router.callback_query(F.data == "go")(go)
        router.callback_query(F.data.startswith("one:"))(one)
        return [router, *real()]
    monkeypatch.setattr(routers, "_sections", sections)
    return ways, got


def _keys(s: Any) -> list[tuple[str, str]]:
    markup = sent(s, "editMessageText")[-1].reply_markup
    assert isinstance(markup, InlineKeyboardMarkup)
    return [(b.text, str(b.callback_data)) for row in markup.inline_keyboard for b in row]


def _ops(s: Any) -> set[str]:
    return {op for op, _ in s.agent.actors if op.split(".")[0] not in ("access", "identity")}


def _button(n: int) -> str:
    return FriendCB(action="gen_link", device_id=n).pack()


async def test_a_user_picks_among_his_own_and_then_the_lent_to_him_with_the_reasons_he_sees(sockdir, probe):
    held = [lent(20), lent(21, "Watch")]
    shut = [DeviceClosure(device=21, reasons=["user"], shown=["user"])]
    async with entry(sockdir, person(*held)) as s:
        dp, _ = await section(s, [device(1, "NAS", gateway=True), device(3)], held=held, held_closures=shut)
        await press(s, dp, "go")
        free = device_label.icon(gateway=False, reasons=frozenset(), handover=False, online=False)
        closed = device_label.icon(gateway=False, reasons=frozenset({"user"}), handover=False, online=False)
        assert free != closed
        assert _keys(s) == [(f"{free} Phone", _button(3)), (f"{free} Tablet", _button(20)), (f"{closed} Watch", _button(21)),
                            (chat_words.TO_MENU, MENU.pack())]
        assert {a for op, a in s.agent.actors if op in _ops(s)} == {f"telegram:{UID}"} and s.agent.keys == []
        assert probe[1] == [None], "выбор — ещё не выдача"


async def test_a_guest_with_one_device_gets_it_at_once_and_nothing_of_a_profile_is_asked(sockdir, probe):
    held = [lent(20)]
    async with entry(sockdir, person(*held, own=False)) as s:
        dp, fakes = await section(s, [], held=held)
        await press(s, dp, "go")
        assert _ops(s) == {"devices.held", "configs.of_device"}
        assert [dict(c) for c in fakes.devices.calls_of("held")] == [{"holder": HOLDER}]
        (message,) = sent(s, "sendMessage")
        assert VPN in message.text and message.reply_markup == FINISHER
        assert [int(d.id) for d in probe[1]] == [20]


async def test_a_guest_with_several_picks_among_the_lent_only(sockdir, probe):
    held = [lent(20), lent(21, "Watch")]
    async with entry(sockdir, person(*held, own=False)) as s:
        dp, _ = await section(s, [], held=held)
        await press(s, dp, "go")
        assert [data for _, data in _keys(s)] == [_button(20), _button(21), MENU.pack()]
        assert _ops(s) == {"devices.held", "traffic.of_held", "blocks.device"}


@pytest.mark.parametrize("asked", [False, True], ids=["nothing_lent", "way_without_the_lent"])
async def test_the_lent_are_asked_only_when_there_are_and_the_section_wants_them(sockdir, probe, asked):
    held = [lent(20)] if asked else []
    probe[0][0] = _way(held=not asked)
    async with entry(sockdir, person(*held)) as s:
        dp, _ = await section(s, [device(3)], held=held)
        await press(s, dp, "go")
        assert _ops(s) == {"devices.list", "configs.of_device"} and [int(d.id) for d in probe[1]] == [3]


async def test_nothing_to_issue_is_the_toast_of_the_section(sockdir, probe):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, [device(1, "NAS", gateway=True)])
        await press(s, dp, "go")
        assert [(a.text, a.show_alert) for a in sent(s, "answerCallbackQuery")] == [(NOTHING, True)]
        assert s.tg.names() == ["answerCallbackQuery"] and probe[1] == [None]


async def test_without_an_exit_the_content_is_bare_not_the_live_menu_and_the_section_goes_on(sockdir, probe):
    probe[0][0] = _way(finisher=None)
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, [device(3)])
        nav.set_live(s.db, HERE, 77)
        await press(s, dp, "one:3")
        (message,) = sent(s, "sendMessage")
        assert message.text == f"<code>{VPN}</code>\n\n{issue_words.finish_link('Phone')}" and message.reply_markup is None
        assert nav.live(s.db, HERE) == 77 and len(content.pop(s.db, HERE)) == 1, "ключ — служебное, а не меню"
        assert [int(d.id) for d in probe[1]] == [3]


async def test_a_key_that_did_not_reach_telegram_leaves_a_way_to_the_main(sockdir, probe):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, [device(3)])
        s.tg.reset("sendMessage").on("sendMessage", bad("Bad Request: DUMMY"), ok(message(903)))
        await press(s, dp, "one:3")
        last = sent(s, "sendMessage")[-1]
        assert last.text == issue_words.FAILED and [b.callback_data for r in last.reply_markup.inline_keyboard for b in r] == \
            [MENU.pack()]
        assert probe[1] == [None] and nav.live(s.db, HERE) == 903 and content.pop(s.db, HERE) == []


async def test_a_screen_gives_only_the_devices_it_shows(sockdir, probe):
    probe[0][0] = _way(mine=lambda d: int(d.id) != 3)
    async with entry(sockdir, person()) as s:
        dp, fakes = await section(s, [device(3), device(4)])
        await press(s, dp, "one:3")
        assert [(a.text, a.show_alert) for a in sent(s, "answerCallbackQuery")] == [(Toast.no_device, True)]
        assert fakes.configs.calls_of("of_device") == [] and "deleteMessage" not in s.tg.names()
        await press(s, dp, "one:4")
        assert [d and int(d.id) for d in probe[1]] == [None, 4]


async def test_a_refused_answer_to_the_press_does_not_hide_that_the_key_is_out(sockdir, probe):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, [device(3)])
        s.tg.reset("answerCallbackQuery").on("answerCallbackQuery", bad("Bad Request: query is too old"))
        await press(s, dp, "one:3")
        assert len(sent(s, "sendMessage")) == 1 and [int(d.id) for d in probe[1]] == [3]


async def test_a_device_without_a_key_leads_to_the_main_of_the_role_and_is_not_an_issue(sockdir, probe):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, [device(3, keyed=False)])
        await press(s, dp, "one:3")
        assert [data for _, data in _keys(s)] == ["dd:3:ask", MENU.pack()] and probe[1] == [None]


@pytest.mark.parametrize(("name", "why"), [("denied", "owner"), ("failed", "no_device")])
async def test_a_device_no_longer_his_is_not_found_and_the_menu_stays(sockdir, probe, name, why):
    async with entry(sockdir, person()) as s:
        dp, fakes = await section(s, [device(3)])
        fakes.devices.reset("get").refuse("get", name, {"why": why})
        await press(s, dp, "one:3")
        assert [(a.text, a.show_alert) for a in sent(s, "answerCallbackQuery")] == [(Toast.no_device, True)]
        assert s.tg.names() == ["answerCallbackQuery"] and s.main == [] and probe[1] == [None]


async def test_another_denial_is_the_word_of_the_entry(sockdir, probe):
    async with entry(sockdir, person()) as s:
        dp, fakes = await section(s, [device(3)])
        fakes.devices.reset("get").refuse("get", "denied", {"why": "role"})
        await press(s, dp, "one:3")
        assert len(s.main) == 1 and Toast.no_device not in [a.text for a in sent(s, "answerCallbackQuery")]


async def test_many_lent_devices_are_read_in_batches_the_wire_takes_and_a_gone_one_has_no_reasons(sockdir, probe):
    held = [lent(100 + n, f"D{n}") for n in range(MAX_BATCH + 6)]
    async with entry(sockdir, person(*held, own=False)) as s:
        dp, fakes = await section(s, [], held=held)
        fakes.blocks.reset("device").refuse("device", "denied", {"why": "owner"})
        await press(s, dp, "go")
        sizes = [n for n in s.agent.batches if n > 1]
        assert sum(sizes) == len(held) + 1 and max(sizes) <= MAX_BATCH
        assert _keys(s)[0][1] == _button(100), "снятое между чтениями роняет выбор"
