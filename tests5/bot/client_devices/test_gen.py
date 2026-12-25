"""Выдача глазами пользователя и гостя: выбор под выдачу — экран под главной с дверями-кнопками выдачи, значок — по
причинам, видимым смотрящему, добавленное не ботом — карточка вместо ключа; под ключом — гайд и главная.

Цена ошибки: выбор показывает тихую блокировку; пропавшее между чтениями устройство роняет выбор; под ключом нет выхода.
"""
from __future__ import annotations

from awgbot.agent.blocks.model import DeviceClosure
from awgbot.bot.callbacks import FriendCB, HelpCB, Menu
from awgbot.bot.keyboards.issue import BELOW
from awgbot.proto.frame import MAX_BATCH
from awgbot.render import device_label
from awgbot.render import issue as words
from awgbot.render.devices import terms
from tests5.bot._entry import entry
from tests5.bot.devices._gen import device, lent, person, press, section, sent


def _shown(s) -> str:
    return sent(s, "editMessageText")[-1].rich_message.html


async def test_the_pick_shows_the_link_or_whose_it_is_and_the_reasons_the_viewer_sees(sockdir):
    held = [lent(20, "Tablet"), lent(21, "Watch")]
    async with entry(sockdir, person(*held)) as s:
        dp, _ = await section(s, [device(3)], held=held,
                              held_closures=[DeviceClosure(device=21, reasons=["user"], shown=["user"])])
        await press(s, dp, "m:gen_link")
        html = _shown(s)
        free = device_label.icon(gateway=False, reasons=frozenset(), handover=False, online=False)
        closed = device_label.icon(gateway=False, reasons=frozenset({"user"}), handover=False, online=False)
        assert words.PICK in html and words.LINK in html
        for label, data in ((f"{free} Phone", "d:gen_link:3"), (f"{free} Tablet", "d:gen_link:20"), (f"{closed} Watch", "d:gen_link:21")):
            assert f'data="{data}">{label}<' in html
        assert html.count(terms.of("Bob")) == 2, "у переданного — чьё оно"


async def test_many_lent_devices_are_read_in_batches_the_wire_takes_and_a_gone_one_has_no_reasons(sockdir):
    held = [lent(100 + n, f"D{n}") for n in range(MAX_BATCH + 6)]
    async with entry(sockdir, person(*held, own=False)) as s:
        dp, fakes = await section(s, [], held=held)
        fakes.blocks.reset("device").refuse("device", "denied", {"why": "owner"})
        await press(s, dp, "fr:gen_link:0")
        sizes = [n for n in s.agent.batches if n > 1]
        assert sum(sizes) == len(held) + 1 and max(sizes) <= MAX_BATCH
        assert FriendCB(action="gen_link", device_id=100).pack() in _shown(s), "снятое между чтениями роняет выбор"


async def test_under_the_key_there_are_the_guide_below_it_and_the_main_of_the_role(sockdir):
    for own, home in ((True, Menu(action="main")), (False, FriendCB(action="refresh"))):
        held = [] if own else [lent(20)]
        async with entry(sockdir, person(*held, own=own)) as s:
            dp, _ = await section(s, [device(3)] if own else [], held=held)
            await press(s, dp, "m:gen_link" if own else "fr:gen_link:0")
            markup = sent(s, "sendMessage")[-1].reply_markup
            assert [b.callback_data for r in markup.inline_keyboard for b in r] == [HelpCB(platform=BELOW).pack(), home.pack()]
