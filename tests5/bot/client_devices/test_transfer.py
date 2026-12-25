"""«🔀 Передать» и «новое» у приглашения: вопрос открывает диалог только у своего с ключом и без кода;
передача — одним `devices.handover` из открытого подтверждения, карточка остаётся живым меню со строкой приглашения,
приглашение с кодом и пояснение — новыми сообщениями под ней. Без диалога и вторым нажатием — устаревшая кнопка. Исход неизвестен — карточка и отказ
окном, диалог закрыт: повтор не выпускает второй код. Новый код — один на нажатия, пришедшие, пока он выпускается;
погашенное им приглашение из чата уходит.

Цена ошибки: два кода двойным нажатием (первый, уже отправленный другу, погашен); передача чужого или переданного;
повтор после потерянного ответа выпускает второй код.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from awgbot.agent.blocks.model import Closure
from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.proto.errors import ApiError
from awgbot.render import chat
from awgbot.render.devices import card, invite, terms, transfer
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, toast_cap
from awgbot.bot import errors
from tests5.bot._entry import entry
from tests5.bot.client_devices._stand import (HELD, LENT, MID, OWN, UID, USER, answers, calls, dispatcher, edits, fsm, press,
                                              section, sent, stale_said)
from tests5.bot.devices._gen import message
from tests5.kit.tg import ok

ASK, YES = DeviceCB(action="transfer", device_id=OWN), DeviceCB(action="transfer_yes", device_id=OWN)


@pytest.mark.parametrize("n, change", [(LENT, {}), (HELD, {}), (OWN, {"keyed": False}), (OWN, {"handover": True})],
                         ids=["lent", "held", "keyless", "pending"])
async def test_only_your_own_keyed_device_without_a_code_is_handed_over(n, change, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.devices[n] = replace(w.devices[n], **change)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, DeviceCB(action="transfer", device_id=n))
        assert answers(s) == [(toast_cap(Toast.no_device), True)] and edits(s) == []
        assert await fsm(s, dp).get_state() is None


async def test_handing_over_from_the_open_dialog_sends_the_invite_once(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        s.tg.sent.clear()
        await press(s, dp, YES)
        assert w.calls("devices", "handover") == [{"device": OWN}]
        got = sent(s)
        assert len(got) == 2 and "DUMMYCODE1" in got[0] and got[1] == invite.sent("dev1"), "приглашение и завершитель"
        assert terms.INVITED in edits(s)[-1] and rich.HR not in edits(s)[-1], "карточка — без вопроса и с приглашением"
        assert calls(s, "deleteMessage") == [] and nav.live(s.db, Place(UID)) == MID, "она и осталась живым меню"
        s.tg.sent.clear()
        await press(s, dp, YES)
        assert len(w.calls("devices", "handover")) == 1 and stale_said(s)


async def test_two_touches_at_once_issue_one_code(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        await asyncio.gather(press(s, dp, YES), press(s, dp, YES))
        assert len(w.calls("devices", "handover")) == 1


async def test_handing_over_without_the_dialog_is_a_stale_button(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, YES)
        assert w.calls("devices", "handover") == [] and stale_said(s)


async def test_an_unknown_outcome_shows_the_card_with_the_refusal_and_closes_the_dialog(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.fakes["devices"].reset("handover").raises("handover", ApiError("timeout", {}))
        dp = dispatcher(s)
        await press(s, dp, ASK)
        s.tg.sent.clear()
        await press(s, dp, YES)
        assert answers(s) == [(toast_cap(errors.said("timeout")), True)] and len(edits(s)) == 1 and sent(s) == []
        assert rich.HR not in edits(s)[0], "карточка прочитана заново, вопроса нет"
        assert await fsm(s, dp).get_data() == {}
        s.tg.sent.clear()
        await press(s, dp, YES)
        assert len(w.calls("devices", "handover")) == 1 and stale_said(s), "повтор не выпускает второй код"


async def test_a_refusal_with_a_known_outcome_keeps_the_dialog(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        real = w.handover
        w.fakes["devices"].reset("handover").raises("handover", ApiError("failed", {"why": "no_device"}))
        w.fakes["devices"].answer_with("handover", lambda device: real(device))
        dp = dispatcher(s)
        await press(s, dp, ASK)
        s.tg.sent.clear()
        await press(s, dp, YES)
        assert answers(s) == [(toast_cap(Toast.no_device), True)]
        await press(s, dp, YES)
        assert len(w.calls("devices", "handover")) == 2


async def test_two_touches_at_once_issue_one_new_code(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.devices[OWN] = replace(w.devices[OWN], handover=True)
        dp = dispatcher(s)
        s.tg.sent.clear()
        again = DeviceCB(action="reinvite", device_id=OWN)
        await asyncio.gather(press(s, dp, again), press(s, dp, again))
        assert w.calls("devices", "handover_regenerate") == [{"device": OWN}]
        assert (chat.STALE_MENU, None) in answers(s) and len(sent(s)) == 2


async def test_the_next_new_code_takes_the_dead_invite_out_of_the_chat(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.devices[OWN] = replace(w.devices[OWN], handover=True)
        dp = dispatcher(s)
        s.tg.reset("sendMessage").on("sendMessage", *(ok(message(n)) for n in (701, 702, 703, 704)))
        again = DeviceCB(action="reinvite", device_id=OWN)
        await press(s, dp, again)
        s.tg.sent.clear()
        await press(s, dp, again)
        assert len(w.calls("devices", "handover_regenerate")) == 2
        assert [i for m in calls(s, "deleteMessages") for i in m.message_ids] == [701, 702]
        assert content.pop(s.db, Place(UID)) == [703, 704] and nav.live(s.db, Place(UID)) == MID


async def test_a_code_the_friend_has_already_used_is_said_over_the_fresh_card(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.fakes["devices"].reset("handover_regenerate").refuse("handover_regenerate", "failed", {"why": "no_handover"})
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, DeviceCB(action="reinvite", device_id=LENT))
        assert answers(s) == [(transfer.CLAIMED, True)] and len(edits(s)) == 1
        assert DeviceCB(action="reinvite", device_id=LENT).pack() not in edits(s)[-1]


@pytest.mark.parametrize("reasons, said", [(["user"], True), ([], False), (["expiry"], False)],
                         ids=["mine", "open", "expired"])
async def test_the_confirmation_says_your_own_block_ends_with_the_invite_taken(reasons, said, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.closures[OWN] = Closure(reasons=reasons, shown=reasons)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        assert (transfer.UNBLOCKS in edits(s)[-1]) is said
        await press(s, dp, YES)
        w.devices[OWN] = replace(w.devices[OWN], handover=True)
        await press(s, dp, DeviceCB(action="open", device_id=OWN))
        assert (card.UNBLOCKS_THEN in edits(s)[-1]) is said and terms.INVITED in edits(s)[-1]


async def test_a_device_closed_by_the_admin_opens_no_confirmation(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.closures[OWN] = Closure(reasons=["admin_notified", "user"], shown=["admin_notified", "user"])
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, ASK)
        assert answers(s) == [(terms.UNSENT_BLOCKED, True)] and edits(s) == []
        assert await fsm(s, dp).get_state() is None
        w.devices[OWN] = replace(w.devices[OWN], handover=True)
        await press(s, dp, DeviceCB(action="open", device_id=OWN))
        assert terms.INVITED in edits(s)[-1] and card.UNBLOCKS_THEN not in edits(s)[-1], "не разблокируется"


@pytest.mark.parametrize("why, said", [("blocked", terms.UNSENT_BLOCKED), ("withheld", terms.UNSENT)])
@pytest.mark.parametrize("op, cb", [("handover", YES), ("handover_regenerate", DeviceCB(action="reinvite", device_id=OWN))],
                         ids=["code", "new-code"])
async def test_a_refusal_for_the_block_of_the_admin_says_only_what_the_owner_may_know(op, cb, why, said, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.fakes["devices"].reset(op).refuse(op, "failed", {"why": why})
        dp = dispatcher(s)
        await press(s, dp, ASK)
        s.tg.sent.clear()
        await press(s, dp, cb)
        assert answers(s) == [(said, True)] and edits(s) == [] and sent(s) == []
