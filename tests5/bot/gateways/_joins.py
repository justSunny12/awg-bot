"""Заявка на подключение шлюза над подставным агентом (`_stand.py`): сама заявка, её команда, выдача нажатием-пробой, строка
хода доставкой живого сообщения и текст, присланный человеком."""
from __future__ import annotations

import dataclasses

import pytest
from aiogram import Router
from aiogram.types import CallbackQuery

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Issued, Join, JoinHost
from awgbot.bot import live, screens
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.events.compose import Note
from awgbot.bot.gateways import joining
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.tg import pace as tg_pace
from awgbot.proto import events as ev
from awgbot.render.textfmt import rich
from tests5.bot._entry import WHEN
from tests5.bot.events._kit import event
from tests5.bot.gateways._stand import AT, UID
from tests5.bot.profiles._card import body

JID, OLD = "00000000000000a1", "00000000000000a0"
NOTE_MID = 900                                     # «готовлю» — новым сообщением под меню
CMD = "curl -fsSL https://example.org/i.sh | sudo bash -s -- --join AWGJ1.DUMMY"
PROBE = GwSlotCB(action="probe_join", slot=0)
NAME = "Вега <b>"


def join_of(state: str = "waiting", kind: str = "new", *, hosts: int = 0, left: int = 3, jid: str = JID) -> Join:
    got = [JoinHost(addr=f"203.0.113.{n + 1}", host=f"pi{n}") for n in range(hosts)]
    return Join(slot=2, id=jid, kind=kind, state=state, name=NAME, row=kind != "new", version="5.0.0", kit=False,  # type: ignore[arg-type]
                expires_at=AT, hosts=got, left=left)


SERVED = {"slots": (slots_api.Api, ("join_issue", "join", "join_command", "join_code", "join_cancel"))}


@pytest.fixture
def held(monkeypatch):
    """Заявка слота 2 и её команда; `held["join"]` — что ответит `slots.join`, `held["cmd"]` — `slots.join_command`."""
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))

    async def listed(_ref, *, link, clock, **_):         # без умолчаний, как у настоящих разделов: забытое имя — не экран
        return rich.para("probe-list"), common.under(at_root=True)
    monkeypatch.setitem(screens._BUILDERS, (kb.LIST_KIND, ADMIN), listed)
    return {"join": join_of(), "cmd": CMD, "kind": "new"}


def wire(h, held) -> None:
    slots = h.modules["slots"]
    slots.answer_with("join", lambda slot: held["join"])
    slots.answer_with("join_command", lambda slot, join: held["cmd"] if held["join"] and join == held["join"].id else None)
    slots.answer_with("join_issue", lambda kind, slot, device, carry_keep: Issued(command=CMD, join=held["join"],
                                                                                   replaced=None))
    router = Router(name="probe.join")

    async def probe(cb: CallbackQuery, state, db, link, **data):
        await joining.issue(cb, db, link, state, dict(data, link=link), kind=held["kind"], slot=None,
                            device=None, host=common.LIST)
    router.callback_query(GwSlotCB.filter())(probe)
    h.dp.include_router(router)
    h.dp.sub_routers.insert(0, h.dp.sub_routers.pop())        # раньше обработчика устаревших кнопок


def on(h, mid: int = NOTE_MID) -> list[str]:
    return [body(m) for m in h.s.tg.sent if getattr(m, "message_id", None) == mid and m.__api_method__ == "editMessageText"]


async def typed(h, text: str, uid: int = UID, *, to: int | None = None) -> int:
    """Сообщение человека `uid`; `to` — ответом на сообщение бота. Ответ — номер присланного."""
    reply = {} if to is None else {"reply_to_message": {"message_id": to, "date": WHEN, "chat": {"id": uid, "type": "private"}}}
    upd = h.s.says(uid, text, extra=reply)
    await h.dp.feed_update(h.s.bot, upd)
    return upd.message.message_id


async def deliver(h, variant: str, *, slot: int = 2, jid: str = JID, **fields) -> None:
    one = event(ev.evt_gateway_join_progress, variant, fields={"slot": slot, "join": jid, "state": "waiting", **fields})
    one = dataclasses.replace(one, live=joining.key(slot, jid), live_end=variant in ("done", "closed"))
    note = Note(f"tpl-{variant}", None, True)
    await live.deliver(h.s.link, h.s.bot, h.s.db, Place(UID), one, note, pace=tg_pace.of(h.s.bot))


__all__ = ["CMD", "JID", "NAME", "NOTE_MID", "OLD", "PROBE", "SERVED", "deliver", "held", "join_of", "on", "typed", "wire"]
