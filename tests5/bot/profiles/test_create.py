"""Новый профиль, приглашение и удаление над подставным агентом: срок мастера — пара «завести → выпустить» двумя
действиями одной обработки (ключи `…:1`, `…:2`) от администратора чата; повтор доставки нажатия срока — те же ключи:
заведение отвечает прежним профилем (второго нет), выпуск — «код уже выдан», диалог закрыт, на месте мастера —
карточка, всплывашка; вида периода нет в настройках — отказ, диалог жив и следующий срок заводит; мастера нет —
ни одного вызова агента, главная; ввод вне границ договора — переспрос без шага; отказы удаления и перевыпуска —
всплывашкой, удаление одно на нажатие.

Цена ошибки: повтор доставки Telegram заводит второй профиль или молча гасит показанный код; отказ срока теряет
мастер; кнопка старого мастера заводит профиль без имени; число не по форме договора — «внутренняя ошибка».
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.devices import api as devices_api
from awgbot.agent.identity.model import Issued
from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Removed
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import GraceState, KindLabel, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, links, routers
from awgbot.bot.callbacks import ClientCB, Menu, PeriodCB, PresetCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import card, common, create, delete, listing
from awgbot.bot.inputs import DEVICES_MAX, NAME_MAX, TRAFFIC_GB_MAX
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes, Moment, Page
from awgbot.render.profiles import create as create_words
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._chat import NOT_FOUND_EDIT
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ME as BOT_ME
from tests5.kit.tg import bad, ok

UID, MID, P = 7, 500, 6
ME = f"telegram:{UID}"
GB = 2 ** 30
PAIR = ("people.create", "users.invite")


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def _profile() -> Profile:
    return Profile(id=P, name="M", kind="owner", service=False, admin=False, state="pending", participant=None,
                   device_limit=3, created_at="2026-09-15T12:00:00+05:00")


SUB = Sub(profile=P, kind="year", start=Moment("2026-09-15T12:00:00+05:00"), end=Moment("2027-09-15T12:00:00+05:00"),
          end_shown=Moment("2027-09-15T12:00:00+05:00"), status="active", left_s=86400, warned=False,
          grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=0, pause_used=0,
          can_pause=False, can_resume=False)
ZERO = Flow(rx=Bytes(0), tx=Bytes(0))
USAGE = Usage(profile=P, limit=Bytes(100 * GB), bonus=Bytes(0), bonus_granted=False, month=ZERO, period=ZERO,
              rf_month=ZERO,
              resets_at=Moment("2027-10-01T00:00:00+05:00"))
KINDS = [KindLabel(kind="month", label=""), KindLabel(kind="year", label=""), KindLabel(kind="never", label="")]
SCREEN = ("screen", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="s", callback_data="x:s")]]))


async def _section(s, monkeypatch) -> tuple[Any, Any]:
    """Подставной агент раздела; карточка, список и главная — заглушками (их чтения проверяют свои тесты)."""
    people = s.agent.module("people", _narrow(people_api.Api, "create", "remove"))
    people.answer("create", _profile()).answer("remove", Removed(done=True, kept=[], gone=[]))
    users = s.agent.module("users", _narrow(users_api.Api, "get", "invite"))
    users.answer("get", _profile()).answer("invite", Issued(code="CDUMMY0001", expires_at=None))
    s.agent.module("subscription", _narrow(subscription_api.Api, "get", "kinds")).answer("get", SUB).answer(
        "kinds", KINDS)
    s.agent.module("traffic", _narrow(traffic_api.Api, "month")).answer("month", USAGE)
    s.agent.module("devices", _narrow(devices_api.Api, "list")).answer("list", Page(items=()))
    s.tg.on("editMessageText", ok(True))
    for module in (card, listing):
        monkeypatch.setattr(module, "parts", _screen)
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return people, users


async def _screen(*_: Any, **__: Any) -> tuple[str, InlineKeyboardMarkup]:
    return SCREEN


@pytest.fixture
def mains(monkeypatch) -> list[int]:
    shown: list[int] = []

    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        shown.append(ctx["place"].chat)
        return SCREEN
    monkeypatch.setattr(home, "MAINS", {"admin": main})
    return shown


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _press(s, dp, data: Any) -> Any:
    update = s.presses(UID, data.pack(), mid=MID)
    await dp.feed_update(s.bot, update)
    return update


async def _wizard(s, dp) -> None:
    await _press(s, dp, Menu(action="add_client"))
    await dp.feed_update(s.bot, s.says(UID, "M"))
    await _press(s, dp, PresetCB(kind="new_devs", val=3))
    await _press(s, dp, PresetCB(kind="new_traffic", val=100))


async def _dialog(s, dp) -> tuple[Any, Any]:
    ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
    return await ctx.get_state(), await ctx.get_data()


def _alerts(s) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery" and m.show_alert]


def _acts(s) -> list[tuple[str, str | None]]:
    return [(op, a) for op, a in s.agent.actors if op in PAIR or op == "people.remove"]


async def test_the_period_creates_then_issues_in_one_update_from_the_admin(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        assert [(c["name"], c["device_limit"], c["kind"], c["traffic_limit"]) for c in people.calls_of("create")] \
            == [("M", 3, "year", 100 * GB)]
        assert [c["profile"] for c in users.calls_of("invite")] == [P]
        assert _acts(s) == [("people.create", ME), ("users.invite", ME)]
        first, second = s.agent.keys
        assert first.endswith(":1") and second.endswith(":2") and first[:-2] == second[:-2]
        assert await _dialog(s, dp) == (None, {})
        sent = [m.text for m in s.tg.sent if m.__api_method__ == "sendMessage"]
        assert any("start=CDUMMY0001" in t for t in sent)


async def test_a_repeated_period_press_is_the_same_profile_and_no_second_code(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        dp = _dp(s)
        await _wizard(s, dp)
        state, data = await _dialog(s, dp)
        update = s.presses(UID, PeriodCB(kind="year", ctx="create", ref=0, keep=1).pack(), mid=MID)
        await dp.feed_update(s.bot, update)
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        await ctx.set_state(state)                  # повтор пришёл, пока мастер ещё числился открытым
        await ctx.set_data(data)
        before = len(s.tg.sent)
        await dp.feed_update(s.bot, update)
        assert len(people.calls_of("create")) == 1 and len(users.calls_of("invite")) == 1
        assert len(s.agent.keys) == 4 and s.agent.keys[:2] == s.agent.keys[2:]
        assert await _dialog(s, dp) == (None, {})
        again = s.tg.sent[before:]
        # приглашение с кодом — выданное: уходит со следующим экраном, живым становится карточка на месте мастера
        assert [m.__api_method__ for m in again] == ["deleteMessage", "editMessageText", "answerCallbackQuery"]
        assert again[1].text == SCREEN[0] and again[2].show_alert
        assert not any(m.__api_method__ == "sendMessage" for m in again)


async def test_an_unknown_period_keeps_the_wizard_and_the_next_period_creates(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        people.reset("create").refuse("create", "failed", {"why": "kind", "kind": "month"}).answer("create",
                                                                                                   _profile())
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, PeriodCB(kind="month", ctx="create", ref=0, keep=1))
        assert users.calls_of("invite") == [] and len(_alerts(s)) == 1
        assert (await _dialog(s, dp))[1].get("traffic_gb") == 100
        await _press(s, dp, PeriodCB(kind="never", ctx="create", ref=0, keep=0))
        assert [c["kind"] for c in people.calls_of("create")] == ["month", "never"]
        assert len(users.calls_of("invite")) == 1


async def test_a_period_without_the_wizard_calls_no_action_and_shows_the_main(sockdir, monkeypatch, mains):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        await _press(s, _dp(s), PeriodCB(kind="month", ctx="create", ref=0, keep=1))
        assert people.calls_of("create") == [] and users.calls_of("invite") == []
        assert len(_alerts(s)) == 1 and mains == [UID]


async def test_input_beyond_the_contract_is_asked_again_and_the_wizard_stays(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        dp = _dp(s)
        await _press(s, dp, Menu(action="add_client"))
        await dp.feed_update(s.bot, s.says(UID, "Я" * (NAME_MAX + 1)))
        assert (await _dialog(s, dp))[1].get("name") is None
        await dp.feed_update(s.bot, s.says(UID, "Я" * NAME_MAX))
        await _press(s, dp, PresetCB(kind="new_devs", val=-1))
        for said in (str(DEVICES_MAX + 1), "５"):
            await dp.feed_update(s.bot, s.says(UID, said))
        assert (await _dialog(s, dp))[1].get("limit") is None
        await dp.feed_update(s.bot, s.says(UID, "0"))
        await _press(s, dp, PresetCB(kind="new_traffic", val=-1))
        await dp.feed_update(s.bot, s.says(UID, str(TRAFFIC_GB_MAX + 1)))
        state, data = await _dialog(s, dp)
        assert data.get("traffic_gb") is None and data["limit"] == 0 and data["name"] == "Я" * NAME_MAX
        assert state is not None and s.agent.keys == []


@pytest.mark.parametrize("op,why", [("remove", "service"), ("remove", "no_profile"), ("invite", "active")])
async def test_a_refused_delete_or_reissue_is_one_toast(sockdir, monkeypatch, op, why):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        fake = people if op == "remove" else users
        fake.reset(op).refuse(op, "failed", {"why": why})
        dp = _dp(s)
        if op == "remove":
            await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), delete.DELETE, P)
        await _press(s, dp, ClientCB(action="delete_yes" if op == "remove" else "regen_invite", client_id=P))
        # приглашение уже не нужно — карточка устарела: после всплывашки свежая на её месте
        fresh = ["editMessageText"] if why == "active" else []
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery", *fresh] and s.tg.sent[0].show_alert
        assert len(fake.calls_of(op)) == 1


async def test_a_delete_is_one_removal_by_the_admin_and_the_list_below(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, _ = await _section(s, monkeypatch)
        dp = _dp(s)
        await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), delete.DELETE, P)
        await _press(s, dp, ClientCB(action="delete_yes", client_id=P))
        assert [c["profile"] for c in people.calls_of("remove")] == [P]
        assert _acts(s) == [("people.remove", ME)] and len(s.agent.keys) == 1
        # список новым меню, затем всплывашка; нажатое — не живое меню: остаётся без кнопок действия, следа нет
        assert [m.__api_method__ for m in s.tg.sent] == ["sendMessage", "answerCallbackQuery", "editMessageReplyMarkup"]
        assert s.tg.sent[2].reply_markup is None and s.tg.sent[0].text == SCREEN[0] and s.tg.sent[1].text
        assert {s.tg.sent[0].chat_id, s.tg.sent[2].chat_id} == {UID}   # держателям говорит агент, не обработчик


async def test_a_refused_issue_after_the_creation_puts_the_card_in_place_of_the_wizard(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        users.reset("invite").refuse("invite", "timeout", {})
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        assert len(people.calls_of("create")) == 1 and await _dialog(s, dp) == (None, {})
        assert [m.text for m in s.tg.sent if m.__api_method__ == "editMessageText"][-1] == SCREEN[0]
        assert await s.db.run(nav.live, Place(UID)) == MID and len(_alerts(s)) == 1


async def test_when_the_card_also_fails_the_next_period_press_issues_without_a_second_profile(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        users.reset("invite").refuse("invite", "timeout", {}).answer("invite", Issued(code="CDUMMY0002",
                                                                                      expires_at=None))
        failed: list[int] = []

        async def once(*_: Any, **__: Any) -> tuple[str, InlineKeyboardMarkup]:
            if not failed:
                failed.append(1)
                raise RemoteError("unavailable")
            return SCREEN
        monkeypatch.setattr(card, "parts", once)
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        assert len(people.calls_of("create")) == 1 and len(users.calls_of("invite")) == 2
        assert any("start=CDUMMY0002" in (m.text or "") for m in s.tg.sent if m.__api_method__ == "sendMessage")
        assert await _dialog(s, dp) == (None, {})


async def test_a_repeated_press_with_the_wizard_message_gone_shows_one_live_card(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        dp = _dp(s)
        await _wizard(s, dp)
        state, data = await _dialog(s, dp)
        update = s.presses(UID, PeriodCB(kind="year", ctx="create", ref=0, keep=1).pack(), mid=MID)
        await dp.feed_update(s.bot, update)
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        await ctx.set_state(state)
        await ctx.set_data(data)
        s.tg.reset("editMessageText").on("editMessageText", bad(NOT_FOUND_EDIT))
        s.tg.sent.clear()
        await dp.feed_update(s.bot, update)
        assert await s.db.run(nav.live, Place(UID)) != MID                        # живое — карточка новым сообщением
        assert MID in [m.message_id for m in s.tg.sent if m.__api_method__ == "deleteMessage"]
        assert [m.text for m in s.tg.sent if m.__api_method__ == "sendMessage"] == [SCREEN[0]]


async def test_the_bot_name_is_taken_from_the_bot_before_the_issue(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        _, users = await _section(s, monkeypatch)
        monkeypatch.setattr(links, "bot_name", lambda port: "")
        s.tg.on("getMe", ok(BOT_ME))
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        name = BOT_ME["username"]
        assert name and any(f"t.me/{name}?start=CDUMMY0001" in (getattr(m, "text", None) or "") for m in s.tg.sent)


async def test_no_bot_name_means_no_issue(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        _, users = await _section(s, monkeypatch)
        monkeypatch.setattr(links, "bot_name", lambda port: "")
        s.tg.on("getMe", bad("Bad Request: no name"))
        monkeypatch.setattr(s.bot, "_me", None, raising=False)
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        assert users.calls_of("invite") == []


async def test_a_created_profile_gone_before_the_issue_makes_the_wizard_stale(sockdir, monkeypatch, mains):
    """Заведённый пропал, пока мастер ждал выпуска: слова устаревшего диалога, главная, диалог пуст, второго
    заведения нет — а не всплывашка «профиля нет» на каждом следующем нажатии."""
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        users.reset("invite").refuse("invite", "timeout", {})

        async def broken(*_: Any, **__: Any) -> tuple[str, InlineKeyboardMarkup]:
            raise RemoteError("unavailable")
        monkeypatch.setattr(card, "parts", broken)
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        assert (await _dialog(s, dp))[1].get(create.MADE) == P
        users.reset("get").refuse("get", "failed", {"why": NO_PROFILE})
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        assert [m.text for m in _alerts(s)] == [toast_cap(create_words.STALE_DIALOG)]
        assert mains == [UID] and await _dialog(s, dp) == (None, {})
        assert len(people.calls_of("create")) == 1 and len(users.calls_of("invite")) == 1


async def test_a_creation_refused_with_no_profile_is_the_toast_of_the_section(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        people.reset("create").refuse("create", "failed", {"why": NO_PROFILE})
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, PeriodCB(kind="year", ctx="create", ref=0, keep=1))
        assert [m.text for m in _alerts(s)] == [toast_cap(common.GONE[NO_PROFILE])]
        assert users.calls_of("invite") == []
