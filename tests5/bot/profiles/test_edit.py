"""Правка условий профиля над подставным агентом: тумблер «уведомить» уходит аргументом действия (по умолчанию —
уведомить, после тумблера — нет, новый экран лимита — снова уведомить); ввод вне границ договора — переспрос без
вызова агента; повтор доставки того же ввода — тот же ключ действия, второй записи нет. Каждый вызов — от
администратора чата, одно действие на обработку. Отказы: занятая запись лимита оставляет диалог открытым — следующий
ввод доходит до второй записи; профиль пропал к вводу — записи нет, диалог пуст, главная; к нажатию — одна
всплывашка; пропал между чтениями сборщика экрана (`edit`, `cl`) — экрана нет, а не упавший сборщик.

Цена ошибки: владелец узнаёт о правке, которую администратор просил провести молча (или не узнаёт о той, о
которой просил сказать); число не по форме договора превращается во «внутреннюю ошибку» вместо переспроса; повтор
доставки Telegram записывает предел дважды; администратор застревает в диалоге пропавшего профиля или теряет
ввод после занятой записи.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import GraceState, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, LimitSet, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import routers
from awgbot.bot.agent import acting
from awgbot.bot.callbacks import ClientCB, PresetCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import card, edit
from awgbot.bot.inputs import DEVICES_MAX, NAME_MAX, TRAFFIC_GB_MAX
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes, Moment
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID, P = 7, 500, 3
ME = f"telegram:{UID}"
GONE = {"why": NO_PROFILE}
BUSY = {"why": "busy"}


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def _profile(limit: int = 3) -> Profile:
    return Profile(id=P, name="A", kind="owner", service=False, admin=False, state="active", participant=P,
                   device_limit=limit, created_at="2026-09-01T12:00:00+05:00")


SUB = Sub(profile=P, kind="year", start=Moment("2026-09-15T12:00:00+05:00"), end=Moment("2027-09-15T12:00:00+05:00"),
          end_shown=Moment("2027-09-15T12:00:00+05:00"), status="active", left_s=86400, warned=False,
          grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=0, pause_used=0,
          can_pause=False, can_resume=False)
ZERO = Flow(rx=Bytes(0), tx=Bytes(0))
USAGE = Usage(profile=P, limit=Bytes(0), bonus=Bytes(0), bonus_granted=False, month=ZERO, period=ZERO, rf_month=ZERO,
              resets_at=Moment("2027-10-01T00:00:00+05:00"))


async def _section(s) -> tuple[Any, Any]:
    """Подставной агент правки: профиль, места, подписка, трафик; действия отвечают по договору."""
    users = s.agent.module("users", _narrow(users_api.Api, "get", "name_put", "limit_put"))
    users.answer("get", _profile()).answer_with("limit_put", lambda profile, device_limit, notify: _profile(
        device_limit)).answer("name_put", _profile())
    s.agent.module("devices", _narrow(devices_api.Api, "seats")).answer(
        "seats", Seat(profile=P, used=2, limit=3, free=True))
    s.agent.module("subscription", _narrow(subscription_api.Api, "get")).answer("get", SUB)
    traffic = s.agent.module("traffic", _narrow(traffic_api.Api, "month", "limit_profile_put"))
    traffic.answer("month", USAGE).answer("limit_profile_put", LimitSet(limit=Bytes(0), opened=False))
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    # первое обновление — по новому соединению: окно ожидания вызова короче переподключения под нагрузкой
    await until(lambda: s.link.held() not in (None, old))
    return users, traffic


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _press(s, dp, data: Any) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data.pack(), mid=MID))


def _cb(action: str) -> ClientCB:
    return ClientCB(action=action, client_id=P)


async def test_notify_goes_as_the_argument_and_a_new_limit_screen_resets_it(sockdir):
    async with entry(sockdir) as s:
        users, traffic = await _section(s)
        dp = _dp(s)
        five = PresetCB(kind="cli_devs", ref=P, val=5)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, five)
        await _press(s, dp, _cb("edit_limit"))      # пресет закрыл экран лимита: тумблер — на новом
        await _press(s, dp, _cb("ntf_cli_devs"))
        await _press(s, dp, five)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, five)
        assert [c["notify"] for c in users.calls_of("limit_put")] == [True, False, True]
        await _press(s, dp, _cb("edit_traffic"))
        await _press(s, dp, _cb("ntf_cli_traffic"))
        await _press(s, dp, PresetCB(kind="cli_traffic", ref=P, val=100))
        assert [(c["limit"], c["notify"]) for c in traffic.calls_of("limit_profile_put")] == [(100 * 2 ** 30, False)]
        acts = {"users.limit_put", "traffic.limit_profile_put"}
        assert [a for op, a in s.agent.actors if op in acts] == [ME] * 4
        assert len(s.agent.keys) == len(set(s.agent.keys)) == 4          # по ключу на нажатие с действием


async def test_typed_notify_comes_from_the_dialog_of_the_toggle(sockdir):
    async with entry(sockdir) as s:
        users, _ = await _section(s)
        dp = _dp(s)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, _cb("ntf_cli_devs"))
        await _press(s, dp, PresetCB(kind="cli_devs", ref=P, val=-1))
        await dp.feed_update(s.bot, s.says(UID, "7"))
        assert [(c["device_limit"], c["notify"]) for c in users.calls_of("limit_put")] == [(7, False)]


async def test_input_beyond_the_contract_is_asked_again_without_calling_the_agent(sockdir):
    async with entry(sockdir) as s:
        users, traffic = await _section(s)
        dp = _dp(s)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, PresetCB(kind="cli_devs", ref=P, val=-1))
        for said in (str(DEVICES_MAX + 1), "много", "-1", "５"):
            await dp.feed_update(s.bot, s.says(UID, said))
        await _press(s, dp, _cb("edit_traffic"))
        await _press(s, dp, PresetCB(kind="cli_traffic", ref=P, val=-1))
        await dp.feed_update(s.bot, s.says(UID, str(TRAFFIC_GB_MAX + 1)))
        await _press(s, dp, _cb("edit_name"))
        for said in ("Я" * (NAME_MAX + 1), "   "):
            await dp.feed_update(s.bot, s.says(UID, said))
        assert users.calls_of("limit_put") == [] and users.calls_of("name_put") == []
        assert traffic.calls_of("limit_profile_put") == []
        asked = [m for m in s.tg.sent if m.__api_method__ == "sendMessage"]
        assert len(asked) == 7                                             # переспрос на каждый ввод
        assert s.agent.keys == []
        await dp.feed_update(s.bot, s.says(UID, "Я" * NAME_MAX))         # диалог жив: граница сама проходит
        assert [c["name"] for c in users.calls_of("name_put")] == ["Я" * NAME_MAX]


async def test_a_repeated_delivery_of_the_same_input_is_the_same_key_and_no_second_write(sockdir):
    async with entry(sockdir) as s:
        users, _ = await _section(s)
        dp = _dp(s)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, PresetCB(kind="cli_devs", ref=P, val=-1))
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        state, data = await ctx.get_state(), await ctx.get_data()
        typed = s.says(UID, "7")
        await dp.feed_update(s.bot, typed)
        await ctx.set_state(state)                  # повтор пришёл, пока диалог ещё числился открытым
        await ctx.set_data(data)
        await dp.feed_update(s.bot, typed)
        assert len(s.agent.keys) == 2 and s.agent.keys[0] == s.agent.keys[1]
        assert len(users.calls_of("limit_put")) == 1


PRESSES = (_cb("edit"), _cb("edit_name"), _cb("edit_limit"), _cb("edit_traffic"), _cb("ntf_cli_devs"),
           _cb("ntf_cli_traffic"), PresetCB(kind="cli_devs", ref=P, val=5), PresetCB(kind="cli_devs", ref=P, val=-1),
           PresetCB(kind="cli_traffic", ref=P, val=100), PresetCB(kind="cli_traffic", ref=P, val=-1))


@pytest.fixture
def mains(monkeypatch) -> list[int]:
    """Главная администратора — заглушкой: чаты, где её собирали."""
    shown: list[int] = []

    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        shown.append(int(ctx["chat_id"]))
        return "main", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"admin": main})
    return shown


async def _dialog(s, dp) -> tuple[Any, Any]:
    ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
    return await ctx.get_state(), await ctx.get_data()


@pytest.mark.parametrize("kind", ["cli_devs", "cli_traffic"])
async def test_a_busy_write_keeps_the_dialog_open_and_the_next_input_writes(sockdir, mains, kind):
    async with entry(sockdir) as s:
        users, traffic = await _section(s)
        if kind == "cli_devs":
            fake, op, arg = users, "limit_put", "device_limit"
            users.reset(op).refuse(op, "failed", BUSY).answer_with(
                op, lambda profile, device_limit, notify: _profile(device_limit))
        else:
            fake, op, arg = traffic, "limit_profile_put", "limit"
            traffic.reset(op).refuse(op, "failed", BUSY).answer(op, LimitSet(limit=Bytes(0), opened=False))
        dp = _dp(s)
        await _press(s, dp, _cb("edit_limit" if kind == "cli_devs" else "edit_traffic"))
        await _press(s, dp, PresetCB(kind=kind, ref=P, val=-1))
        await dp.feed_update(s.bot, s.says(UID, "7"))
        assert (await _dialog(s, dp))[0] is not None                     # отказ записи — диалог открыт
        await dp.feed_update(s.bot, s.says(UID, "8"))
        unit = 1 if kind == "cli_devs" else 2 ** 30
        assert [c[arg] for c in fake.calls_of(op)] == [7 * unit, 8 * unit]
        assert await _dialog(s, dp) == (None, {})
        assert mains == []


@pytest.mark.parametrize("kind", ["name", "cli_devs", "cli_traffic"])
async def test_a_profile_gone_by_the_input_is_no_write_an_empty_dialog_and_the_main(sockdir, mains, kind):
    async with entry(sockdir) as s:
        users, traffic = await _section(s)
        dp = _dp(s)
        if kind != "name":
            await _press(s, dp, _cb("edit_limit" if kind == "cli_devs" else "edit_traffic"))
        await _press(s, dp, _cb("edit_name") if kind == "name" else PresetCB(kind=kind, ref=P, val=-1))
        # ввод лимита трафика профиль не читает — пропажу видит его первое чтение, трафик месяца
        reader, op = (traffic, "month") if kind == "cli_traffic" else (users, "get")
        reader.reset(op).refuse(op, "failed", GONE)
        await dp.feed_update(s.bot, s.says(UID, "Ксения" if kind == "name" else "7"))
        assert users.calls_of("name_put") == [] and users.calls_of("limit_put") == []
        assert traffic.calls_of("limit_profile_put") == []
        assert await _dialog(s, dp) == (None, {})
        assert mains == [UID]


@pytest.mark.parametrize("data", PRESSES, ids=[d.pack() for d in PRESSES])
async def test_a_press_on_a_gone_profile_is_one_toast(sockdir, data):
    async with entry(sockdir) as s:
        users, _ = await _section(s)
        users.reset("get").refuse("get", "failed", GONE)
        await _press(s, _dp(s), data)
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery"]
        assert s.tg.sent[0].show_alert and s.tg.sent[0].text


async def test_a_profile_gone_between_the_reads_of_a_screen_is_no_screen(sockdir):
    async with entry(sockdir) as s:
        _, traffic = await _section(s)
        traffic.reset("month").refuse("month", "failed", GONE)
        with acting(ME):
            assert await edit._screen(P, link=s.link, clock=None) is None
            assert await card._screen(P, link=s.link, clock=None) is None
            traffic.reset("month").refuse("month", "failed", BUSY)      # иной отказ — наружу, как был
            for screen in (edit._screen, card._screen):
                with pytest.raises(RemoteError):
                    await screen(P, link=s.link, clock=None)
