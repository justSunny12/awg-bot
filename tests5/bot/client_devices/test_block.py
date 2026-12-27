"""«🔒 Заблокировать» пользователя и гостя: подтверждение открывает диалог, блокировка своей кнопкой исполняется только
из него — одним действием `blocks.device_block(n, user)`, карточка на месте и всплывашка, диалог закрыт. Без
открытого подтверждения (кнопка прежнего сообщения, перезапуск) и вторым нажатием — устаревшая кнопка без действия.
Блокировка — перезапись: отказ агента (`busy`, `timeout`) и пропавшее устройство оставляют подтверждение живым,
повтор проходит.

Цена ошибки: блокировка по кнопке старого сообщения; второе нажатие — второе действие; после сбоя связи
подтверждение не повторить.
"""
from __future__ import annotations

import pytest

from awgbot.bot import dialog
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.handlers.client.devices import block
from awgbot.proto.errors import ApiError
from awgbot.render.devices import block as words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._entry import entry
from tests5.bot.client_devices._stand import (GUEST, HELD, LENT, MINE, OWN, USER, answers, dispatcher, edits, fsm, press,
                                              section, stale_said)

WHO = pytest.mark.parametrize("who, n", [(USER, OWN), (GUEST, HELD)], ids=["user", "guest"])


def ask(n: int) -> BlockCB:
    return BlockCB(target="dev", action="menu_block", ref=n)


def do(n: int) -> BlockCB:
    return BlockCB(target="dev", action="block", ref=n, kind="user")


@WHO
async def test_the_confirmation_opens_the_dialog_and_acts_nothing(who, n, sockdir):
    async with entry(sockdir, who) as s:
        w = await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, ask(n))
        assert len(edits(s)) == 1 and answers(s) == [(None, None)]
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{block.KIND}:{n}"
        assert w.calls("blocks", "device_block") == []


@WHO
async def test_blocking_from_the_open_dialog_is_one_own_block_and_the_card(who, n, sockdir):
    async with entry(sockdir, who) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ask(n))
        s.tg.sent.clear()
        await press(s, dp, do(n))
        assert w.calls("blocks", "device_block") == [{"device": n, "reason": "user"}]
        assert answers(s) == [(words.BLOCKED, False)] and len(edits(s)) == 1, "карточка на месте и всплывашка"
        assert await fsm(s, dp).get_data() == {}, "диалог закрыт"


async def test_blocking_without_the_open_confirmation_is_a_stale_button(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, do(OWN))
        assert w.calls("blocks", "device_block") == [] and stale_said(s)


async def test_a_confirmation_of_another_device_does_not_block_this_one(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ask(OWN))
        s.tg.sent.clear()
        await press(s, dp, do(HELD))
        assert w.calls("blocks", "device_block") == [] and stale_said(s)


async def test_a_second_press_blocks_once(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ask(OWN))
        await press(s, dp, do(OWN))
        s.tg.sent.clear()
        await press(s, dp, do(OWN))
        assert len(w.calls("blocks", "device_block")) == 1 and stale_said(s)


@pytest.mark.parametrize("refusal", ["busy", "timeout"])
async def test_a_refusal_of_the_agent_keeps_the_confirmation_and_a_retry_blocks(refusal, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        real = w.block
        w.fakes["blocks"].reset("device_block").raises("device_block", ApiError(refusal, {}))
        w.fakes["blocks"].answer_with("device_block", lambda device, reason: real(device))
        dp = dispatcher(s)
        await press(s, dp, ask(OWN))
        s.tg.sent.clear()
        await press(s, dp, do(OWN))
        assert len(answers(s)) == 1 and answers(s)[0][0] != words.BLOCKED and edits(s) == [], "отказ сказан, экран прежний"
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{block.KIND}:{OWN}", "подтверждение живо"
        s.tg.sent.clear()
        await press(s, dp, do(OWN))
        assert len(w.calls("blocks", "device_block")) == 2 and answers(s) == [(words.BLOCKED, False)]


async def test_a_device_gone_while_confirming_is_the_alert_of_gone(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ask(OWN))
        w.devices.pop(OWN)
        s.tg.sent.clear()
        await press(s, dp, do(OWN))
        assert answers(s) == [(toast_cap(Toast.no_device), True)] and edits(s) == []


async def test_the_owner_does_not_unblock_what_the_friend_holds_blocked(sockdir):
    """Кнопка прежней карточки: устройство уже у друга, и «своя блокировка» на нём — его."""
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.closures[LENT] = MINE
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, BlockCB(target="dev", action="menu_unblock", ref=LENT))
        assert w.calls("blocks", "device_unblock") == [] and w.closures[LENT] == MINE
        assert answers(s) == [(toast_cap(Toast.no_device), True)] and edits(s) == []
