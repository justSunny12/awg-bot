"""«❓ Как подключить» из-под ключа, из живого меню и из уведомления: гайд — один экран, ключ над ним живёт, пока человек
из гайда не вышел.

Цена ошибки: ключ исчезает раньше, чем его скопировали, или остаётся в чате навсегда; под ключом остаются кнопки —
второе меню; уведомление превращается в гайд.
"""
from __future__ import annotations

from awgbot.bot.callbacks import DeviceCB, GuideCB, HelpCB, Menu
from awgbot.bot.keyboards.issue import BELOW
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.render.guide import help as words
from tests5.bot._entry import entry
from tests5.bot.devices._gen import MID, UID, device, message, person
from tests5.bot.guide._stand import calls, press, screen, section
from tests5.kit.tg import ok

HERE = Place(UID)
KEY, GUIDE, STEP = MID, 701, 702


def _gone(s) -> list[int]:
    return [m.message_id for m in calls(s, "deleteMessage")] + [i for m in calls(s, "deleteMessages") for i in m.message_ids]


async def test_the_key_stays_over_the_guide_until_it_is_left(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, own=[device(1)])
        s.tg.reset("sendRichMessage").on("sendRichMessage", ok(message(GUIDE))).on("editMessageReplyMarkup", ok(True))
        s.tg.reset("sendMessage").on("sendMessage", ok(message(STEP)))
        content.add(s.db, HERE, KEY, issued=1_790_000_000)
        await press(s, dp, HelpCB(platform=BELOW), mid=KEY)
        assert words.ASK in screen(s) and nav.live(s.db, HERE) == GUIDE
        assert [(m.message_id, m.reply_markup) for m in calls(s, "editMessageReplyMarkup")] == [(KEY, None)]
        await press(s, dp, HelpCB(platform="android"), mid=GUIDE)
        await press(s, dp, GuideCB(guide="connect", step=0), mid=GUIDE)
        await press(s, dp, DeviceCB(action="gen_guide", device_id=1), mid=GUIDE)
        assert nav.live(s.db, HERE) == STEP and KEY not in _gone(s), "шаг гайда унёс ключ"
        await press(s, dp, Menu(action="main"), mid=STEP)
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
