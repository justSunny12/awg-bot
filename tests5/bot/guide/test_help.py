"""«❓ Как подключить» из-под ключа, из живого меню и из уведомления: гайд — один экран, ключ над ним живёт, пока человек
из гайда не вышел. Гайд, открытый у устройства, заново его не спрашивает, а из-под выданного кода не выдаёт его второй раз.

Цена ошибки: ключ исчезает раньше, чем его скопировали, или остаётся в чате навсегда; под ключом остаются кнопки —
второе меню; уведомление превращается в гайд; в конце гайда человек снова выбирает устройство, чей код висит выше.
"""
from __future__ import annotations

import re

import pytest

from awgbot.bot.callbacks import GuideCB, HelpCB, Menu
from awgbot.bot.keyboards.guide import route
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.render.guide import connected, setup
from awgbot.render.guide import help as words
from awgbot.render.guide import steps as step_words
from tests5.bot._entry import entry
from tests5.bot.devices._gen import MID, UID, device, message, person
from tests5.bot.guide._stand import buttons, calls, press, screen, section
from tests5.kit.tg import ok

HERE = Place(UID)
KEY, GUIDE = MID, 701


def _gone(s) -> list[int]:
    return [m.message_id for m in calls(s, "deleteMessage")] + [i for m in calls(s, "deleteMessages") for i in m.message_ids]


async def test_the_key_stays_over_the_guide_until_it_is_left(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, own=[device(1)])
        s.tg.reset("sendRichMessage").on("sendRichMessage", ok(message(GUIDE))).on("editMessageReplyMarkup", ok(True))
        content.add(s.db, HERE, KEY, issued=1_790_000_000)
        await press(s, dp, GuideCB(guide="root", dev=1, kind="link"), mid=KEY)
        assert words.ASK in screen(s) and nav.live(s.db, HERE) == GUIDE
        assert [(m.message_id, m.reply_markup) for m in calls(s, "editMessageReplyMarkup")] == [(KEY, None)]
        await press(s, dp, GuideCB(guide="android", dev=1, kind="link"), mid=GUIDE)
        await press(s, dp, GuideCB(guide="android", step=route.GIVEN, dev=1, kind="link"), mid=GUIDE)
        assert nav.live(s.db, HERE) == GUIDE and _gone(s) == [], "шаг гайда унёс ключ"
        await press(s, dp, Menu(action="main"), mid=GUIDE)
        assert KEY in _gone(s) and content.pop(s.db, HERE) == []


async def test_from_the_live_menu_it_opens_in_place(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s)
        await press(s, dp, HelpCB(platform="root"))
        assert words.ASK in screen(s) and calls(s, "sendRichMessage") == [] and nav.live(s.db, HERE) == MID


async def test_from_a_notice_it_opens_below_and_the_notice_stays(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s)
        s.tg.reset("sendRichMessage").on("sendRichMessage", ok(message(GUIDE)))
        await press(s, dp, HelpCB(platform="root"), mid=300)
        assert len(calls(s, "sendRichMessage")) == 1 and calls(s, "editMessageText") == []
        assert nav.live(s.db, HERE) == GUIDE and _gone(s) == [MID], "уходит прежнее меню, а не уведомление"


def _shown_buttons(s) -> list[str]:
    """Кнопки последнего показа: ряды в тексте и клавиатура."""
    last = [m for m in s.tg.sent if m.__api_method__ in ("editMessageText", "editMessageMedia", "sendMessage", "sendRichMessage")][-1]
    rich = getattr(last, "rich_message", None)
    return re.findall(r'data="([^"]+)"', rich.html if rich is not None else "") + buttons(last.reply_markup)


async def _through(s, dp, name: str, kind: str) -> list[str]:
    """Пройти гайд платформы вперёд до конца по его же кнопкам; ответ — данные нажатого."""
    await press(s, dp, GuideCB(guide="root", dev=1, kind=kind), mid=KEY)
    went = [next(d for d in _shown_buttons(s) if d.startswith(f"g:{name}:"))]
    while True:
        await press(s, dp, went[-1], mid=GUIDE)
        now = GuideCB.unpack(went[-1])
        ahead = [d for d in _shown_buttons(s) if d.startswith("g:") and (g := GuideCB.unpack(d)).guide != "toggle"
                 and (g.guide, g.step) > (now.guide, now.step)] if now.guide == name else []
        if not ahead:
            return went
        went.append(ahead[0])


@pytest.mark.parametrize("kind", sorted(connected.USE))
@pytest.mark.parametrize("name", route.PLATFORMS)
async def test_the_guide_from_under_the_code_never_asks_for_the_device_again(sockdir, name, kind):
    """Весь путь — одно сообщение под кодом; в конце — что сделать с кодом выше, без выбора и второй выдачи."""
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1), device(2)])
        photo = {**message(GUIDE), "text": None, "caption": "c",
                 "photo": [{"file_id": "DUMMY", "file_unique_id": "u", "width": 1, "height": 1}]}
        s.tg.reset("sendRichMessage").on("sendRichMessage", ok(message(GUIDE))).on("editMessageReplyMarkup", ok(True)) \
            .on("editMessageMedia", ok(photo))
        went = await _through(s, dp, name, kind)
        assert screen(s) == connected.given(kind)
        assert all(GuideCB.unpack(d).dev == 1 and GuideCB.unpack(d).kind == kind for d in went)
        assert f.devices.calls_of("list") == [] and f.configs.calls_of("of_device") == []
        assert len(calls(s, "sendRichMessage")) == 1 and calls(s, "sendMessage") == [], "шаги гайда легли новыми сообщениями"
        back = GuideCB.unpack(_shown_buttons(s)[0])
        assert (back.guide, back.step, back.dev, back.kind) == (name, route.INSTALLED.get(name, step_words.count(name) - 1), 1, kind)
        assert step_words.text(name, back.step) is not None


async def test_the_guide_of_a_created_device_ends_with_its_own_issue(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1, "Phone"), device(2)])
        await press(s, dp, GuideCB(guide="root", dev=1))
        assert GuideCB(guide="android", dev=1).pack() in _shown_buttons(s)
        await press(s, dp, GuideCB(guide="android", dev=1))
        done = _shown_buttons(s)[0]
        await press(s, dp, done)
        assert screen(s) == setup.text("Phone") and f.devices.calls_of("list") == []


def test_every_way_of_issue_has_its_word():
    from awgbot.bot.issue import KINDS
    assert set(connected.USE) == set(KINDS)
