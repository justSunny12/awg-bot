"""Правка условий профиля над подставным агентом: тумблер «уведомить» уходит аргументом действия (по умолчанию —
уведомить, после тумблера — нет, новый экран лимита — снова уведомить); ввод вне границ договора — переспрос без
вызова агента; повтор доставки того же ввода — тот же ключ действия, второй записи нет. Каждый вызов — от
администратора чата, одно действие на обработку.

Цена ошибки: владелец узнаёт о правке, которую администратор просил провести молча (или не узнаёт о той, о
которой просил сказать); число не по форме договора превращается во «внутреннюю ошибку» вместо переспроса; повтор
доставки Telegram записывает предел дважды.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import GraceState, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, LimitSet, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.callbacks import ClientCB, PresetCB
from awgbot.bot.handlers.admin.profiles.edit import NAME_MAX
from awgbot.bot.inputs import DEVICES_MAX, TRAFFIC_GB_MAX
from awgbot.proto.types import Bytes, Moment
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID, P = 7, 500, 3
ME = f"telegram:{UID}"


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
# ответ Telegram на отправку: дата числом — ответ проходит через JSON подставного Telegram
SENT = {"message_id": 900, "date": 1_790_000_000, "chat": {"id": UID, "type": "private"},
        "from": {"id": 1, "is_bot": True, "first_name": "Alpha"}, "text": "m"}
USAGE = Usage(profile=P, limit=Bytes(0), bonus=Bytes(0), bonus_granted=False, month=ZERO, period=ZERO, rf_month=ZERO)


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
    s.tg.on("editMessageText", ok(True)).reset("sendMessage").on("sendMessage", ok(SENT))
    await s.agent.stop()
    await s.agent.start()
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
        await _press(s, dp, PresetCB(kind="cli_devs", ref=P, val=-1))
        for said in (str(DEVICES_MAX + 1), "много", "-1", "５"):
            await dp.feed_update(s.bot, s.says(UID, said))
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
