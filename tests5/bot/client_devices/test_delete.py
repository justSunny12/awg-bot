"""«🗑 Удалить» пользователя и гостя: подтверждение открывает диалог, удаление исполняется только из него — одним
`devices.remove`, список с итогом всплывашкой, диалог закрыт. Сколько ещё можно добавить — по местам, прочитанным с
подтверждением (предел конечен и место освобождается), у удалённого чужого — без хвоста. Без открытого
подтверждения и вторым нажатием — устаревшая кнопка без действия. Отказ агента (`busy`, `timeout`) оставляет
подтверждение живым. Не осталось ничего — главная; у гостя она собирается входом без удалённого переданного.

Цена ошибки: удаление по кнопке старого сообщения; два удаления двойным нажатием; «можно добавить ещё» неверным
числом; главная гостя по условиям владельца, которые ему уже не открыты.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices.model import Seat
from awgbot.bot import dialog, show
from awgbot.bot.callbacks import DelDeviceCB
from awgbot.bot.handlers.client.devices import delete
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.middleware import CLIENT
from awgbot.proto.errors import ApiError
from awgbot.render.devices import delete as words
from awgbot.render.textfmt import rich
from tests5.bot._entry import entry
from tests5.bot.client_devices._stand import (GUEST, HELD, OWN, P, USER, answers, device, dispatcher, edits, fsm,
                                              press, section, stale_said)
from tests5.bot.client_devices.conftest import MAIN


LISTED = rich.path(*steps(CLIENT, "devices")).removesuffix("</p>")


def ask(n: int) -> DelDeviceCB:
    return DelDeviceCB(device_id=n, stage="ask")


def yes(n: int) -> DelDeviceCB:
    return DelDeviceCB(device_id=n, stage="confirm")


@pytest.mark.parametrize("seat, free", [(Seat(profile=P, used=2, limit=5, free=True), 4),
                                        (Seat(profile=P, used=3, limit=3, free=False), 1),
                                        (Seat(profile=P, used=2, limit=0, free=True), None)],
                         ids=["room", "full", "unlimited"])
async def test_the_seats_said_after_deleting_are_those_read_with_the_confirmation(seat, free, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.seat = seat
        dp = dispatcher(s)
        await press(s, dp, ask(OWN))
        # после удаления агент отдал бы другие места — бот между действием и показом их не читает
        w.seat = Seat(profile=P, used=0, limit=9, free=True)
        s.tg.sent.clear()
        await press(s, dp, yes(OWN))
        assert w.calls("devices", "remove") == [{"device": OWN}]
        shown = edits(s)
        assert len(shown) == 1 and shown[0].startswith(LISTED) and "dev1" not in shown[0], shown
        assert answers(s) == [(words.removed_toast("dev1", free), False)]
        assert await fsm(s, dp).get_data() == {}, "диалог закрыт"


async def test_deleting_a_device_of_a_friend_frees_no_seat(sockdir):
    async with entry(sockdir, USER) as s:
        await section(s)
        dp = dispatcher(s)
        await press(s, dp, ask(HELD))
        s.tg.sent.clear()
        await press(s, dp, yes(HELD))
        assert edits(s)[0].startswith(LISTED) and answers(s) == [(words.removed_toast("dev4", None), False)]


async def test_deleting_without_the_open_confirmation_is_a_stale_button(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, yes(OWN))
        assert w.calls("devices", "remove") == [] and stale_said(s)


async def test_a_second_press_deletes_once(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ask(OWN))
        await press(s, dp, yes(OWN))
        s.tg.sent.clear()
        await press(s, dp, yes(OWN))
        assert len(w.calls("devices", "remove")) == 1 and stale_said(s)


@pytest.mark.parametrize("refusal", ["busy", "timeout"])
async def test_a_refusal_of_the_agent_keeps_the_confirmation(refusal, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        real = w.remove
        w.fakes["devices"].reset("remove").raises("remove", ApiError(refusal, {}))
        w.fakes["devices"].answer_with("remove", lambda device: real(device))
        dp = dispatcher(s)
        await press(s, dp, ask(OWN))
        s.tg.sent.clear()
        await press(s, dp, yes(OWN))
        assert len(answers(s)) == 1 and edits(s) == [], "отказ сказан, экран прежний"
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{delete.KIND}:{OWN}", "подтверждение живо"
        s.tg.sent.clear()
        await press(s, dp, yes(OWN))
        assert len(w.calls("devices", "remove")) == 2 and OWN not in w.devices and len(edits(s)) == 1


async def test_the_guest_deleting_his_last_device_gets_the_main_without_it(mains, sockdir):
    async with entry(sockdir, GUEST) as s:
        w = await section(s, {HELD: device(HELD, profile=5, holder=9)})
        dp = dispatcher(s)
        await press(s, dp, ask(HELD))
        s.tg.sent.clear()
        mains.clear()
        await press(s, dp, yes(HELD))
        assert w.devices == {}
        assert edits(s) == [show.noted(words.removed("dev4", None), MAIN)], "итог на главной"
        assert [m.held for m in mains] == [[]], "главная гостя — входом без удалённого"


async def test_the_guest_with_another_device_left_gets_his_list(mains, sockdir):
    async with entry(sockdir, GUEST) as s:
        await section(s, {HELD: device(HELD, profile=5, holder=9), 6: device(6, profile=5, holder=9)})
        dp = dispatcher(s)
        await press(s, dp, ask(HELD))
        s.tg.sent.clear()
        mains.clear()
        await press(s, dp, yes(HELD))
        assert mains == [] and len(edits(s)) == 1 and MAIN not in edits(s)[0], "список, а не главная"
