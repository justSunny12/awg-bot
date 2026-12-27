"""Сообщение подключения шлюза командой: выдача команды под списком шлюзов, ход заявки правкой того же сообщения, код с
экрана шлюза слоем на нём, отмена подключения и замены.

Цена ошибки: команда с закрытым ключом остаётся в чате после верного кода или оседает в журнале и данных диалога; не тот
код тратит попытку или уходит агенту дважды; кнопка прежней заявки отменяет новую; замена отменяется без вопроса;
оборванная связь выглядит как «не вышло», и человек повторяет уже исполненное.
"""
from __future__ import annotations

import dataclasses
import logging

import pytest
from aiogram import Router
from aiogram.types import CallbackQuery

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import GATEWAY, NO_DEVICE, Device, Removed
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Issued, Join, JoinClosed, JoinHost, JoinVerdict, Revert
from awgbot.bot import dialog, live, screens
from awgbot.bot.callbacks import GoCB, GwFormerCB, GwJoinCB, GwSlotCB
from awgbot.bot.events.compose import Note
from awgbot.bot.gateways import joining
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.handlers.admin.gateways import joining as handler
from awgbot.bot.keyboards.gateways import joining as join_kb
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.bot.store import live as records
from awgbot.bot.tg import pace as tg_pace
from awgbot.proto import events as ev
from awgbot.proto.errors import RemoteError
from awgbot.render import chat, links
from awgbot.render.gateways import joining as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._entry import admin
from tests5.bot.events._kit import event
from tests5.bot.gateways._stand import AT, UID, VEGA, stand
from tests5.bot.profiles._card import body, datas

JID, OLD = "00000000000000a1", "00000000000000a0"
NOTE_MID = 900                                     # «готовлю» — новым сообщением под меню
CMD = "curl -fsSL https://example.org/i.sh | sudo bash -s -- --join AWGJ1.DUMMY"
PROBE = GwSlotCB(action="probe_join", slot=0)
NAME = "Вега <b>"


def _join(state: str = "waiting", kind: str = "new", *, hosts: int = 0, left: int = 3, jid: str = JID) -> Join:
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
    return {"join": _join(), "cmd": CMD, "kind": "new"}


def _wire(h, held) -> None:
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


def _on(h, mid: int = NOTE_MID) -> list[str]:
    return [body(m) for m in h.s.tg.sent if getattr(m, "message_id", None) == mid and m.__api_method__ == "editMessageText"]


async def _typed(h, text: str) -> int:
    upd = h.s.says(UID, text)
    await h.dp.feed_update(h.s.bot, upd)
    return upd.message.message_id


async def _deliver(h, variant: str, **fields) -> None:
    one = event(ev.evt_gateway_join_progress, variant, fields={"slot": 2, "join": JID, "state": "waiting", **fields})
    one = dataclasses.replace(one, live=joining.key(2, JID), live_end=variant in ("done", "closed"))
    note = Note(f"tpl-{variant}", None, True)
    await live.deliver(h.s.link, h.s.bot, h.s.db, Place(UID), one, note, pace=tg_pace.of(h.s.bot))


async def test_the_command_comes_below_the_list_and_the_message_is_bound_to_the_join(sockdir, held, caplog):
    caplog.set_level(logging.DEBUG)
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        await h.press(PROBE)
        shown = _on(h)[-1]
        assert "probe-list" in _on(h, 500)[-1]
        assert CMD in shown and "Вега &lt;b&gt;" in shown and NAME not in shown
        assert datas(shown) == [GwJoinCB(action="code", slot=2, jid=JID).pack(), GwJoinCB(action="cancel", slot=2, jid=JID).pack()]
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
        _wire(h, held)
        h.modules["slots"].reset("join_issue").refuse("join_issue", refusal.name, dict(refusal.data))
        await h.press(PROBE)
        assert said in _on(h)[-1] and CMD not in _on(h)[-1]
        assert await h.s.db.run(records.of, joining.key(2, JID), UID) is None


async def test_a_command_issued_without_an_answer_comes_into_the_same_message(sockdir, held):
    """Ответ агента не пришёл, а заявка завелась: команда — в сообщении, где сказано «исход неизвестен», а не вторым."""
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        h.modules["slots"].reset("join_issue").refuse("join_issue", "timeout", {})
        await h.press(PROBE)
        assert chat.TIMED_OUT in _on(h)[-1]
        sent = [m for m in h.s.tg.sent if m.__api_method__ == "sendMessage"]
        await _deliver(h, "connected")
        assert CMD in _on(h)[-1], "команда ушла мимо ждущего сообщения"
        assert [m for m in h.s.tg.sent if m.__api_method__ == "sendMessage"] == sent
        assert await h.s.db.run(records.of, joining.key(2, JID), UID) == NOTE_MID


async def test_the_progress_redraws_the_command_read_again_and_loses_it_after_the_code(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        await h.press(PROBE)
        held["join"] = _join("connected", hosts=2)
        await _deliver(h, "two_hosts")
        shown = _on(h)[-1]
        assert CMD in shown and "203.0.113.1" in shown and "203.0.113.2" in shown and "tpl-" not in shown
        reads = h.modules["slots"].calls_of("join_command")
        assert reads[-1] == {"slot": 2, "join": JID}
        held["join"], held["cmd"] = _join("accepted"), None
        await _deliver(h, "accepted")
        accepted_ = _on(h)[-1]
        assert words.accepted("Вега", 2)[:20] in _on(h)[-1] and "tpl-" not in _on(h)[-1]
        await _deliver(h, "reconnected")
        assert _on(h)[-1] == accepted_, "шлюз пришёл заново после кода: вводить нечего"
        held["join"] = _join(jid=OLD)
        await _deliver(h, "connected")
        assert _on(h)[-1] == "tpl-connected", "заявку сменила новая — команды старой в сообщении нет"


@pytest.mark.parametrize("row, now, close, want", [
    (True, None, "cancel", words.cancelled(NAME, 2)),
    (False, None, "cancel", words.cancelled("", 0)),
    (True, _join(jid=OLD), "", words.SUPERSEDED),
], ids=["replace", "new", "superseded"])
async def test_a_closed_join_is_named_by_its_kind(sockdir, held, row, now, close, want):
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        await h.press(PROBE)
        slots = h.modules["slots"]
        slots.reset("get")
        if row:
            slots.answer_with("get", lambda slot: dataclasses.replace(VEGA, name=NAME))
        else:
            slots.refuse("get", "failed", {"why": "no_slot"})
        held["join"] = now
        await _deliver(h, "closed", close=close or None)
        assert _on(h)[-1] == want


async def _asked(h, held) -> None:
    _wire(h, held)
    held["join"] = _join("connected", hosts=1)
    await h.press(GwJoinCB(action="code", slot=2, jid=JID), mid=NOTE_MID)


async def test_a_code_button_before_the_gateway_came_or_of_another_join_only_tells(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        await h.press(GwJoinCB(action="code", slot=2, jid=JID), mid=NOTE_MID)
        await h.press(GwJoinCB(action="code", slot=2, jid=OLD), mid=NOTE_MID)
        assert h.answers == [(toast_cap(words.EARLY), True), (toast_cap(words.GONE), True)]
        assert not await h.waiting() and _on(h) == []


async def test_the_code_is_asked_on_the_message_and_the_typed_code_leaves_the_chat(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        await _asked(h, held)
        assert await h.waiting() and words.prompt()[0] in _on(h)[-1] and CMD not in _on(h)[-1]
        held["join"] = _join("connected", hosts=1, left=2)
        h.modules["slots"].answer("join_code", JoinVerdict(result="wrong", left=2, join=held["join"], revert=None))
        typed = await _typed(h, " k7f-2qx ")
        assert any(m.__api_method__ == "deleteMessage" and m.message_id == typed for m in h.s.tg.sent)
        assert h.modules["slots"].calls_of("join_code") == [{"slot": 2, "join": JID, "code": "k7f-2qx"}]
        assert await h.waiting() and "Осталось попыток: 2" in _on(h)[-1] and words.prompt()[0] in _on(h)[-1]
        data = await h.dp.fsm.get_context(bot=h.s.bot, chat_id=UID, user_id=UID).get_data()
        assert CMD not in repr(data), "команда — не в данных диалога"
        h.modules["slots"].reset("join_code").answer("join_code", JoinVerdict(result="ok", left=2, join=_join("accepted"),
                                                                                revert=None))
        await _typed(h, "K7F2QX")
        assert not await h.waiting() and _on(h)[-1] == words.accepted(NAME, 2) and CMD not in _on(h)[-1]


async def test_a_code_out_of_form_does_not_reach_the_agent(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        await _asked(h, held)
        await _typed(h, "K7F-2QX-K7F-2QX-K7F")
        assert h.modules["slots"].calls_of("join_code") == [] and await h.waiting()
        assert rich.para(f"⚠️ {words.FORMAT}") in _on(h)[-1]


async def test_a_second_message_while_the_first_waits_spends_no_try(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        await _asked(h, held)
        ctx = h.dp.fsm.get_context(bot=h.s.bot, chat_id=UID, user_id=UID)
        assert await dialog.take(ctx, handler.CODE_KIND, 2) is not None          # первое ещё ждёт агента
        await _typed(h, "AAAAAA")
        assert h.modules["slots"].calls_of("join_code") == []


@pytest.mark.parametrize("refusal, said, open_", [
    (RemoteError("failed", {"why": "device", "device": "foreign"}, via="agent"), words.DEVICE["foreign"], True),
    (RemoteError("failed", {"why": "address_busy"}, via="agent"), words.ADDRESS_BUSY, True),
    (RemoteError("busy", {"why": "restart"}, via="agent"), words.RESTART, True),
    (RemoteError("unavailable", {"via": "core", "code": "failed"}, via="agent"), chat.HOST_SILENT, True),
    (RemoteError("timeout", {}, via="agent"), chat.TIMED_OUT, False),
], ids=["device", "address", "restart", "host", "unsure"])
async def test_a_refusal_after_the_code_keeps_the_input_unless_the_outcome_is_unknown(sockdir, held, refusal, said, open_):
    async with stand(sockdir, served=SERVED) as h:
        await _asked(h, held)
        h.modules["slots"].refuse("join_code", refusal.name, dict(refusal.data))
        await _typed(h, "AAAAAA")
        assert said in _on(h)[-1] and await h.waiting() is open_
        assert (words.prompt()[0] in _on(h)[-1]) is open_


@pytest.mark.parametrize("result, want", [
    ("refused", words.refused(NAME, 0)),
    ("expired", words.expired(NAME, 0)),
    ("gone", words.GONE),
])
async def test_the_end_of_tries_the_deadline_and_a_closed_join_close_the_input(sockdir, held, result, want):
    async with stand(sockdir, served=SERVED) as h:
        await _asked(h, held)
        h.modules["slots"].answer("join_code", JoinVerdict(result=result, left=0, join=_join("closing"), revert=None))
        await _typed(h, "AAAAAA")
        assert want in _on(h)[-1] and CMD not in _on(h)[-1] and not await h.waiting()


async def test_a_new_gateway_is_cancelled_at_once_and_a_second_press_only_tells(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        ok = Revert(ok=True, end="", why="", text="")
        h.modules["slots"].answer("join_cancel", JoinClosed(join=held["join"], revert=ok)).answer("join_cancel", None)
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        assert _on(h)[-1] == words.cancelled(NAME, 0)
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        assert h.answers[-1] == (toast_cap(words.GONE), True)
        h.modules["slots"].reset("join_cancel").refuse("join_cancel", "failed", {"why": "joined"})
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        assert h.answers[-1] == (toast_cap(words.JOINED), True)


@pytest.mark.parametrize("back, want", [(True, None), (False, "не вернулся")], ids=["back", "no-revert"])
async def test_a_replacement_is_cancelled_only_after_the_question(sockdir, held, back, want):
    held["join"] = _join("waiting", "replace")
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        revert = Revert(ok=back, end="" if back else "refused", why="" if back else "busy", text="")
        h.modules["slots"].answer("join_cancel", JoinClosed(join=held["join"], revert=revert))
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        asked = _on(h)[-1]
        assert h.modules["slots"].calls_of("join_cancel") == [] and words.ask_cancel(NAME)[1] in asked and CMD not in asked
        assert GwJoinCB(action="cancel_yes", slot=2, jid=JID).pack() in datas(asked)
        await h.press(GwJoinCB(action="cancel_yes", slot=2, jid=JID), mid=NOTE_MID)
        await h.press(GwJoinCB(action="cancel_yes", slot=2, jid=JID), mid=NOTE_MID)
        assert len(h.modules["slots"].calls_of("join_cancel")) == 1, "второе нажатие «да» — устаревшая кнопка"
        assert (want or words.cancelled(NAME, 2)) in _on(h)[-1]


def test_the_name_in_an_outcome_is_a_door_only_while_the_gateway_exists():
    """Итоги рисует и нажатие: метка ссылки, которую раскрывает показ событий, осталась бы в тексте служебным знаком."""
    door = GoCB(to=links.param(links.GW, 2)).pack()
    for said in (words.cancelled, words.refused, words.expired):
        assert door in datas(said(NAME, 2)) and not datas(said(NAME, 0)) and rich.is_page(said(NAME, 0))
    for said in (words.accepted(NAME, 2), words.revert_failed(NAME, 2, "busy")):
        assert datas(said) == [door]


async def test_no_to_the_question_brings_the_command_back(sockdir, held):
    held["join"] = _join("waiting", "replace")
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        await h.press(GwJoinCB(action="cancel", slot=2, jid=JID), mid=NOTE_MID)
        await h.press(GwJoinCB(action="cancel_no", slot=2, jid=JID), mid=NOTE_MID)
        back = _on(h)[-1]
        assert CMD in back and "<hr>" not in back and words.CANCEL_REPLACE in back
        await h.press(GwJoinCB(action="cancel_yes", slot=2, jid=JID), mid=NOTE_MID)
        assert h.modules["slots"].calls_of("join_cancel") == []


async def test_a_silent_host_on_redraw_is_said_and_the_message_stays(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        await _asked(h, held)
        before = list(_on(h))
        h.modules["slots"].reset("join_command").refuse("join_command", "unavailable", {"via": "core", "code": "failed"})
        await h.press(GwJoinCB(action="cancel_no", slot=2, jid=JID), mid=NOTE_MID)
        assert _on(h) == before and h.answers[-1][1] is True


async def test_an_unknown_outcome_leaves_the_command_and_the_buttons(sockdir, held):
    """Агент не ответил в срок: заявка открыта, и ввести код или отменить её больше негде — кнопки остаются."""
    async with stand(sockdir, served=SERVED) as h:
        await _asked(h, held)
        h.modules["slots"].refuse("join_code", "timeout", {})
        await _typed(h, "AAAAAA")
        assert chat.TIMED_OUT in _on(h)[-1] and CMD in _on(h)[-1]
        assert GwJoinCB(action="code", slot=2, jid=JID).pack() in _on(h)[-1]


async def test_a_join_not_read_before_the_code_keeps_the_input(sockdir, held):
    """Не прочитана сама заявка: о коде агент не слышал — ввод жив, а не «исход неизвестен»."""
    async with stand(sockdir, served=SERVED) as h:
        await _asked(h, held)
        h.modules["slots"].reset("join").refuse("join", "timeout", {})
        await _typed(h, "AAAAAA")
        assert await h.waiting() and h.modules["slots"].calls_of("join_code") == []


@pytest.mark.parametrize("action, join", [("code", _join("connected", hosts=1)), ("cancel", _join("waiting", "replace"))],
                         ids=["code", "cancel"])
async def test_the_message_of_the_join_takes_the_prompt_of_the_menu_away(sockdir, held, action, join):
    """В меню открыт свой ввод (подпись, порт): присланное после «Ввести код» ушло бы агенту кодом, а не туда."""
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, held)
        held["join"] = join
        ctx = h.dp.fsm.get_context(bot=h.s.bot, chat_id=UID, user_id=UID)
        await ctx.update_data(ctx_kind=kb.LIST_KIND, ctx_ref=0)
        nav.set_live(h.s.db, Place(UID), 4100)
        content.add(h.s.db, Place(UID), 4100)
        await h.press(GwJoinCB(action=action, slot=2, jid=JID), mid=NOTE_MID)
        assert "probe-list" in _on(h, 4100)[-1] and not content.asked(h.s.db, Place(UID), 4100)
        assert await h.waiting() is (action == "code")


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
    _wire(h, held)
    h.s.access.reset("whoami").answer("whoami", dataclasses.replace(admin(UID), profile=ADM))
    devices = h.modules["devices"]
    devices.answer("get", _device(**{"profile": ADM, **kw}))
    devices.answer("remove", Removed(device=PREV, name=PREV_NAME, profile=ADM, holder=None))
    return devices


async def test_the_end_of_a_replacement_asks_about_the_former_device(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        _wire(h, held)
        await h.press(PROBE)
        await _deliver(h, "done", state="linked", prev={"id": PREV, "name": PREV_NAME})
        shown = _on(h)[-1]
        assert words.done("", 2, "").split("«")[0] in shown and words.ask_former(PREV_NAME, PREV) in shown
        assert "<b> (" not in shown, "имя устройства не экранировано"
        assert _answers(shown) == [DROP.pack(), KEEP.pack()]


async def test_the_former_device_is_removed_by_one_press(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        devices = _former(h, held)
        await h.press(DROP, mid=NOTE_MID)
        assert devices.calls_of("remove") == [{"device": PREV}]
        assert _on(h)[-1] == words.done(VEGA.name, 2, "") + words.FORMER_DROPPED and _answers(_on(h)[-1]) == []
        devices.reset("get").refuse("get", "failed", {"why": NO_DEVICE})
        await h.press(DROP, mid=NOTE_MID)                    # второе нажатие, пока правка не дошла
        assert h.answers[-1] == (toast_cap(words.FORMER_GONE), True)
        assert _on(h)[-1].endswith(words.FORMER_DROPPED) and len(devices.calls_of("remove")) == 1


async def test_the_former_device_kept_stays_under_its_name(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        devices = _former(h, held)
        await h.press(KEEP, mid=NOTE_MID)
        assert devices.calls_of("remove") == []
        assert _on(h)[-1] == words.done(VEGA.name, 2, "") + words.former_kept(PREV_NAME, PREV) and _answers(_on(h)[-1]) == []


@pytest.mark.parametrize("now", [{"gateway": True}, {"holder": 9}, {"profile": 77}, {"name": "Ноутбук"}])
async def test_a_former_device_already_in_use_is_not_removed_from_an_old_message(sockdir, held, now):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        devices = _former(h, held, **now)
        await h.press(DROP, mid=NOTE_MID)
        assert devices.calls_of("remove") == [] and _on(h) == []
        assert h.answers == [(toast_cap(words.FORMER_TAKEN), True)]


async def test_a_refused_removal_keeps_the_question(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        devices = _former(h, held)
        devices.reset("remove").refuse("remove", "failed", {"why": GATEWAY})
        await h.press(DROP, mid=NOTE_MID)
        assert _on(h) == [] and h.answers == [(toast_cap(words.FORMER_TAKEN), True)]


async def test_the_answer_stands_alone_when_the_slot_is_gone(sockdir, held):
    async with stand(sockdir, served=WITH_DEVICES) as h:
        _former(h, held)
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": "no_slot"})
        await h.press(DROP, mid=NOTE_MID)
        assert _on(h)[-1] == words.FORMER_DROPPED
