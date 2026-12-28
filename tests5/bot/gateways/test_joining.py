"""Сообщение подключения шлюза командой: выдача команды под списком шлюзов, ход заявки правкой того же сообщения, отмена
подключения и замены (код с экрана шлюза — `test_joincode.py`).

Цена ошибки: команда с закрытым ключом остаётся в чате, когда шлюз уже пришёл, или оседает в журнале; кнопка прежней
заявки отменяет новую; замена отменяется без вопроса; приглашение прислать код пропадает с первым же нажатием.
"""
from __future__ import annotations

import dataclasses
import logging

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import GATEWAY, NO_DEVICE, Device, Removed
from awgbot.agent.slots.model import JoinClosed, Revert
from awgbot.bot.callbacks import GoCB, GwFormerCB, GwJoinCB
from awgbot.bot.gateways import joining
from awgbot.bot.keyboards.gateways import joining as join_kb
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.bot.store import live as records
from awgbot.proto.errors import RemoteError
from awgbot.render import chat, links
from awgbot.render.gateways import joining as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._entry import admin
from tests5.bot.gateways._joins import (  # noqa: F401 — фикстура held
    CMD,
    JID,
    NAME,
    NOTE_MID,
    OLD,
    PROBE,
    SERVED,
    deliver,
    held,
    join_of,
    on,
    wire,
)
from tests5.bot.gateways._stand import AT, UID, VEGA, stand
from tests5.bot.profiles._card import datas


async def test_the_command_comes_below_the_list_and_the_message_is_bound_to_the_join(sockdir, held, caplog):
    caplog.set_level(logging.DEBUG)
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        await h.press(PROBE)
        shown = on(h)[-1]
        assert "probe-list" in on(h, 500)[-1]
        assert CMD in shown and "Вега &lt;b&gt;" in shown and NAME not in shown
        assert datas(shown) == [GwJoinCB(action="cancel", slot=2, jid=JID).pack()]
        assert await h.s.db.run(records.of, joining.key(2, JID), UID) == NOTE_MID
        assert len(h.modules["slots"].calls_of("join_issue")) == 1
        assert CMD not in caplog.text, "команда — не в журнал"


@pytest.mark.parametrize("refusal, said", [
    (RemoteError("failed", {"why": "limit"}, via="agent"), words.ISSUE_REFUSED["limit"]),
    (RemoteError("failed", {"why": "device", "device": "busy"}, via="agent"), words.DEVICE["busy"]),
    (RemoteError("busy", {"why": "fleet"}, via="agent"), words.ISSUE_REFUSED["fleet"]),
    (RemoteError("timeout", {}, via="agent"), chat.TIMED_OUT),
], ids=["limit", "device", "fleet", "unsure"])
async def test_a_refused_command_says_why_in_the_same_message(sockdir, held, refusal, said):
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        h.modules["slots"].reset("join_issue").refuse("join_issue", refusal.name, dict(refusal.data))
        await h.press(PROBE)
        assert said in on(h)[-1] and CMD not in on(h)[-1]
        assert await h.s.db.run(records.of, joining.key(2, JID), UID) is None


async def test_a_command_issued_without_an_answer_comes_into_the_same_message(sockdir, held):
    """Ответ агента не пришёл, а заявка завелась: команда — в сообщении, где сказано «исход неизвестен», а не вторым."""
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        h.modules["slots"].reset("join_issue").refuse("join_issue", "timeout", {})
        await h.press(PROBE)
        assert chat.TIMED_OUT in on(h)[-1]
        sent = [m for m in h.s.tg.sent if m.__api_method__ == "sendMessage"]
        await deliver(h, "connected")
        assert CMD in on(h)[-1], "команда ушла мимо ждущего сообщения"
        assert [m for m in h.s.tg.sent if m.__api_method__ == "sendMessage"] == sent
        assert await h.s.db.run(records.of, joining.key(2, JID), UID) == NOTE_MID


async def test_the_progress_redraws_the_message_and_loses_the_command_when_the_gateway_comes(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        await h.press(PROBE)
        await deliver(h, "refused_release", version="6.1.0", need="5.0.0")
        shown = on(h)[-1]
        assert CMD in shown and "6.1.0" in shown and words.prompt()[0] not in shown, "шлюзу нужен другой агент — и команда"
        reads = h.modules["slots"].calls_of("join_command")
        assert reads[-1] == {"slot": 2, "join": JID}
        held["join"] = join_of("connected", hosts=2)
        await deliver(h, "two_hosts")
        shown = on(h)[-1]
        assert CMD not in shown and "203.0.113.1" in shown and "203.0.113.2" in shown and "tpl-" not in shown
        assert words.prompt()[0] in shown and datas(shown) == [GwJoinCB(action="cancel", slot=2, jid=JID).pack()]
        assert h.modules["slots"].calls_of("join_command") == reads, "команды в сообщении нет — и читать её незачем"
        await deliver(h, "refused_release", version="6.1.0", need="5.0.0")
        assert CMD in on(h)[-1], "пришёл шлюз другой линии — ставить его той же командой"
        held["join"], held["cmd"] = join_of("accepted"), None
        await deliver(h, "accepted")
        accepted_ = on(h)[-1]
        assert words.accepted("Вега", 2)[:20] in on(h)[-1] and "tpl-" not in on(h)[-1]
        await deliver(h, "reconnected")
        assert on(h)[-1] == accepted_, "шлюз пришёл заново после кода: вводить нечего"
        held["join"] = join_of(jid=OLD)
        await deliver(h, "connected")
        assert on(h)[-1] == "tpl-connected", "заявку сменила новая — команды старой в сообщении нет"


@pytest.mark.parametrize("row, now, close, want", [
    (True, None, "cancel", words.cancelled(NAME, 2)),
    (False, None, "cancel", words.cancelled("", 0)),
    (True, join_of(jid=OLD), "", words.SUPERSEDED),
], ids=["replace", "new", "superseded"])
async def test_a_closed_join_is_named_by_its_kind(sockdir, held, row, now, close, want):
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        await h.press(PROBE)
        slots = h.modules["slots"]
        slots.reset("get")
        if row:
            slots.answer_with("get", lambda slot: dataclasses.replace(VEGA, name=NAME))
        else:
            slots.refuse("get", "failed", {"why": "no_slot"})
        held["join"] = now
        await deliver(h, "closed", close=close or None)
        assert on(h)[-1] == want


async def test_a_new_gateway_is_cancelled_at_once_and_a_second_press_only_tells(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        ok = Revert(ok=True, end="", why="", text="")
        h.modules["slots"].answer("join_cancel", JoinClosed(join=held["join"], revert=ok)).answer("join_cancel", None)
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        assert on(h)[-1] == words.cancelled(NAME, 0)
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        assert h.answers[-1] == (toast_cap(words.GONE), True)
        h.modules["slots"].reset("join_cancel").refuse("join_cancel", "failed", {"why": "joined"})
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        assert h.answers[-1] == (toast_cap(words.JOINED), True)


@pytest.mark.parametrize("back, want", [(True, None), (False, "не вернулся")], ids=["back", "no-revert"])
async def test_a_replacement_is_cancelled_only_after_the_question(sockdir, held, back, want):
    held["join"] = join_of("waiting", "replace")
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        revert = Revert(ok=back, end="" if back else "refused", why="" if back else "busy", text="")
        h.modules["slots"].answer("join_cancel", JoinClosed(join=held["join"], revert=revert))
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        asked = on(h)[-1]
        assert h.modules["slots"].calls_of("join_cancel") == [] and words.ask_cancel(NAME)[1] in asked and CMD not in asked
        assert GwJoinCB(action="cancel_yes", slot=2, jid=JID).pack() in datas(asked)
        await h.press(GwJoinCB(action="cancel_yes", slot=2, jid=JID), mid=NOTE_MID)
        await h.press(GwJoinCB(action="cancel_yes", slot=2, jid=JID), mid=NOTE_MID)
        assert len(h.modules["slots"].calls_of("join_cancel")) == 1, "второе нажатие «да» — устаревшая кнопка"
        assert (want or words.cancelled(NAME, 2)) in on(h)[-1]


def test_the_name_in_an_outcome_is_a_door_only_while_the_gateway_exists():
    """Итоги рисует и нажатие: метка ссылки, которую раскрывает показ событий, осталась бы в тексте служебным знаком."""
    door = GoCB(to=links.param(links.GW, 2)).pack()
    for said in (words.cancelled, words.refused, words.expired):
        assert door in datas(said(NAME, 2)) and not datas(said(NAME, 0)) and rich.is_page(said(NAME, 0))
    for said in (words.accepted(NAME, 2), words.revert_failed(NAME, 2, "busy")):
        assert datas(said) == [door]


async def test_no_to_the_question_brings_the_command_back(sockdir, held):
    held["join"] = join_of("waiting", "replace")
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        await h.press(GwJoinCB(action="cancel_no", slot=2, jid=JID), mid=NOTE_MID)
        back = on(h)[-1]
        assert CMD in back and "<hr>" not in back and words.CANCEL_REPLACE in back
        await h.press(GwJoinCB(action="cancel_yes", slot=2, jid=JID), mid=NOTE_MID)
        assert h.modules["slots"].calls_of("join_cancel") == []


@pytest.mark.parametrize("variant", ["connected", "two_hosts"])
async def test_a_press_and_a_step_of_the_progress_draw_the_same(sockdir, held, variant):
    """Вопрос об отмене замены закрыли — сообщение ровно то, что нарисовало событие: приглашение кода не теряется."""
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        await h.press(PROBE)
        held["join"] = join_of("connected", "replace", hosts=2 if variant == "two_hosts" else 1)
        await deliver(h, variant)
        drawn = on(h)[-1]
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        assert words.ask_cancel(NAME)[1] in on(h)[-1] and words.prompt()[0] not in on(h)[-1]
        await h.press(GwJoinCB(action="cancel_no", slot=2, jid=JID), mid=NOTE_MID)
        assert on(h)[-1] == drawn and words.prompt()[0] in drawn and words.CANCEL_REPLACE in drawn


async def test_a_silent_host_on_redraw_is_said_and_the_message_stays(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        before = list(on(h))
        h.modules["slots"].reset("join_command").refuse("join_command", "unavailable", {"via": "core", "code": "failed"})
        await h.press(GwJoinCB(action="cancel_no", slot=2, jid=JID), mid=NOTE_MID)
        assert on(h) == before and h.answers[-1][1] is True


async def test_the_question_of_the_join_takes_the_prompt_of_the_menu_away(sockdir, held):
    """В меню открыт свой ввод (подпись, порт), а под сообщением подключения — вопрос: отвечают на него."""
    async with stand(sockdir, served=SERVED) as h:
        wire(h, held)
        held["join"] = join_of("waiting", "replace")
        ctx = h.dp.fsm.get_context(bot=h.s.bot, chat_id=UID, user_id=UID)
        await ctx.update_data(ctx_kind=kb.LIST_KIND, ctx_ref=0)
        nav.touch(h.s.db, Place(UID), 4100)
        content.add(h.s.db, Place(UID), 4100)
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        assert "probe-list" in on(h, 4100)[-1] and not content.asked(h.s.db, Place(UID), 4100)
        assert not await h.waiting()


# ── прежнее устройство после замены ──────────────────────────────────────────

PREV, PREV_NAME, ADM = 40, "Вега <b> (прежнее)", 5
WITH_DEVICES = {**SERVED, "devices": (devices_api.Api, ("get", "remove"))}
DROP, KEEP = (GwFormerCB(action=a, device=PREV, slot=2, sign=join_kb.sign(PREV_NAME)) for a in ("drop", "keep"))


def _answers(shown: str) -> list[str]:
    """Кнопки вопроса; двери имён — не ответы."""
    return [d for d in datas(shown) if d.startswith("gwf:")]


def _device(profile: int, **kw) -> Device:
    base = dict(id=PREV, profile=profile, holder=None, name=PREV_NAME, address="192.0.2.40", iface="awg0", keyed=True,
                gateway=False, foreign=False, handover=False, pair=None, twin_of=None, visible=True, created_at=AT)
    return Device(**{**base, **kw})                      # type: ignore[arg-type]


def _former(h, held, **kw):
    """Прежнее устройство администратора (профиль `ADM`) есть у агента."""
    wire(h, held)
    h.s.access.reset("whoami").answer("whoami", dataclasses.replace(admin(UID), profile=ADM))
    devices = h.modules["devices"]
    devices.answer("get", _device(**{"profile": ADM, **kw}))
    devices.answer("remove", Removed(device=PREV, name=PREV_NAME, profile=ADM, holder=None))
    return devices


async def test_the_end_of_a_replacement_asks_about_the_former_device(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        wire(h, held)
        await h.press(PROBE)
        await deliver(h, "done", state="linked", prev={"id": PREV, "name": PREV_NAME})
        shown = on(h)[-1]
        assert words.done("", 2, "").split("«")[0] in shown and words.ask_former(PREV_NAME, PREV) in shown
        assert "<b> (" not in shown, "имя устройства не экранировано"
        assert _answers(shown) == [DROP.pack(), KEEP.pack()]


async def test_the_former_device_is_removed_by_one_press(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        devices = _former(h, held)
        await h.press(DROP, mid=NOTE_MID)
        assert devices.calls_of("remove") == [{"device": PREV}]
        assert on(h)[-1] == words.done(VEGA.name, 2, "") + words.FORMER_DROPPED and _answers(on(h)[-1]) == []
        devices.reset("get").refuse("get", "failed", {"why": NO_DEVICE})
        await h.press(DROP, mid=NOTE_MID)                    # второе нажатие, пока правка не дошла
        assert h.answers[-1] == (toast_cap(words.FORMER_GONE), True)
        assert on(h)[-1].endswith(words.FORMER_DROPPED) and len(devices.calls_of("remove")) == 1


async def test_the_former_device_kept_stays_under_its_name(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        devices = _former(h, held)
        await h.press(KEEP, mid=NOTE_MID)
        assert devices.calls_of("remove") == []
        assert on(h)[-1] == words.done(VEGA.name, 2, "") + words.former_kept(PREV_NAME, PREV) and _answers(on(h)[-1]) == []


@pytest.mark.parametrize("now", [{"gateway": True}, {"holder": 9}, {"profile": 77}, {"name": "Ноутбук"}])
async def test_a_former_device_already_in_use_is_not_removed_from_an_old_message(sockdir, held, now):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        devices = _former(h, held, **now)
        await h.press(DROP, mid=NOTE_MID)
        assert devices.calls_of("remove") == [] and on(h) == []
        assert h.answers == [(toast_cap(words.FORMER_TAKEN), True)]


async def test_a_refused_removal_keeps_the_question(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        devices = _former(h, held)
        devices.reset("remove").refuse("remove", "failed", {"why": GATEWAY})
        await h.press(DROP, mid=NOTE_MID)
        assert on(h) == [] and h.answers == [(toast_cap(words.FORMER_TAKEN), True)]


async def test_the_answer_stands_alone_when_the_slot_is_gone(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        _former(h, held)
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": "no_slot"})
        await h.press(DROP, mid=NOTE_MID)
        assert on(h)[-1] == words.FORMER_DROPPED
