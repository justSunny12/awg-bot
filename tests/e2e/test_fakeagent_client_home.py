"""Главная, «💳 Подписка», вход в паузу, отсрочка и добавление устройства пользователя на подставном агенте:
обработчики роутера пользователя, макет Bot API, хранилище бота во временном каталоге — без базы агента и
службы хоста.

- главная — одна пачка чтений (профиль, срок, расход, отметка предупреждения, живость сервера, места,
  удерживаемые); держит чужие — вторая пачка: стороны первого удерживаемого; «💳 Подписка» и вопрос
  паузы — по одной пачке; все чтения — от нажавшего;
- отметка «о скором конце уже предупреждали» меняет строку подписки на главной и в «💳 Подписка»;
- отсрочка — действие агента от `telegram:<номер>` под ключом нажатия; кнопка с чужим номером — без
  обращения к агенту; отказ агента — та же всплывашка «неактуально», клавиатура снята;
- новое устройство — действие агента; другу — ещё предел трафика и код передачи, по порядку, под
  одним ключом события с номерами; мест не осталось — строка «Лимит исчерпан…», прочий отказ —
  словами реестра; имя длиннее договора — переспрос без действия.

Цена ошибки: главная, собранная не одной пачкой, показывает места и подписку из разных моментов;
действие мимо агента или не от нажавшего — без прав и журнала; двойное нажатие под одним ключом
создало бы второе устройство.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Parties, Party
from awgbot.agent.identity.model import BindingRef
from awgbot.bot import texts, ui
from awgbot.bot.agent import AgentClient
from awgbot.bot.agent.refusal import tag
from awgbot.bot.callbacks import DeviceCB, GraceCB, Menu, PauseCB, PresetCB
from awgbot.bot.errors import error_line
from awgbot.bot.handlers import client as client_h
from awgbot.bot.inputs import DEVICE_NAME_MAX
from awgbot.bot.store import Store
from awgbot.proto.errors import ApiError
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import CODE, PROFILE, USER, USER_TG

pytestmark = pytest.mark.e2e

GB = 1 << 30
ACTOR = f"telegram:{USER_TG}"
DONOR, HELD = 9, 13
PROFILE_READS = ("users.get", "subscription.get", "traffic.month", "subscription.warned")


class Counting:
    """Транспорт клиента, который считает обходы агента: вызов и пачка — по одному."""

    def __init__(self, inner: FakeAgent) -> None:
        self.inner, self.trips = inner, []

    @property
    def via(self) -> str:
        return self.inner.via

    def call(self, method, params=None, **kw):
        self.trips.append(method)
        return self.inner.call(method, params, **kw)

    def call_batch(self, calls, **kw):
        self.trips.append(tuple(op for op, _p in calls))
        return self.inner.call_batch(calls, **kw)

    def hello(self, **kw):
        return self.inner.hello(**kw)


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=ACTOR, participant=USER, roles=["user"], profile=PROFILE, holder=None,
                                      held=[], name="Vera"))
    return agent


@pytest.fixture()
def world(fake, tmp_path):
    counting = Counting(fake)
    router = client_h.router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(counting), router, role="client", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, USER_TG), counting


def _trips(counting: Counting) -> list:
    return [t for t in counting.trips if t != "access.whoami"]


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _readers(fake: FakeAgent) -> set:
    return {s.actor for s in fake.calls if s.op != "access.whoami"}


# ── главная ──────────────────────────────────────────────────────────────────

async def test_the_main_screen_is_one_batch_of_reads_from_the_presser(fake, world):
    chat, counting = world
    await chat.press(Menu(action="main"))
    assert _trips(counting) == [PROFILE_READS + ("health.server_ok", "devices.count", "devices.held", "routing.shown")]
    assert _readers(fake) == {ACTOR} and fake.acts == []
    assert "Vera" in _sent(chat)[-1]


async def test_plain_start_draws_the_main_screen_over_the_agent(fake, world):
    chat, counting = world
    await chat.say("/start")
    assert _trips(counting) == [PROFILE_READS + ("health.server_ok", "devices.count", "devices.held", "routing.shown")]
    assert "Vera" in _sent(chat)[-1]


async def test_held_devices_take_the_sides_of_the_first_one_in_a_second_trip(fake, world):
    held = replace(fake.samples["devices.get"], id=HELD, name="Held", profile=DONOR, holder=PROFILE)
    fake.answer("devices.held", [held])
    fake.answer("devices.parties", Parties(device=HELD, owner=Party(profile=DONOR, name="Donor", bindings=[
        BindingRef(provider="telegram", subject="7001", label="Donor", handle="")]), holder=None))
    chat, counting = world
    await chat.press(Menu(action="main"))
    trips = _trips(counting)
    assert len(trips) == 2 and trips[1] == "devices.parties"
    assert "Donor" in _sent(chat)[-1]                  # хвост счётчика — ссылкой на владельца


async def test_the_warning_mark_changes_the_subscription_line(fake, world):
    chat, _ = world
    await chat.press(Menu(action="main"))
    await chat.press(Menu(action="info"))
    quiet_main, quiet_sub = _sent(chat)[-2:]
    fake.answer("subscription.warned", True)
    await chat.press(Menu(action="main"))
    await chat.press(Menu(action="info"))
    warned_main, warned_sub = _sent(chat)[-2:]
    assert warned_main != quiet_main and warned_sub != quiet_sub


# ── «💳 Подписка» и вопрос паузы ────────────────────────────────────────────

async def test_the_subscription_screen_is_one_batch(fake, world):
    chat, counting = world
    await chat.press(Menu(action="info"))
    assert _trips(counting) == [PROFILE_READS + ("routing.shown",)]
    assert _readers(fake) == {ACTOR}


async def test_the_pause_question_reads_days_terms_and_mail_in_one_batch(fake, world):
    chat, counting = world
    await chat.press(PauseCB(action="ask", ref=PROFILE))
    assert _trips(counting) == [("subscription.pause_available", "subscription.get", "notify.mail.resume_where")]
    assert fake.acts == [] and _toasts(chat) == []


async def test_no_days_on_a_yearly_term_is_the_exhausted_toast(fake, world):
    fake.answer("subscription.pause_available", 0)
    chat, _ = world
    await chat.press(PauseCB(action="ask", ref=PROFILE))
    assert _toasts(chat) == [texts.pause_limit_exhausted()]


# ── отсрочка ─────────────────────────────────────────────────────────────────

async def test_grace_is_an_agent_action_of_the_presser_under_the_key_of_the_press(fake, world):
    chat, _ = world
    await chat.press(GraceCB(action="take", ref=PROFILE))
    assert [(d.op, d.actor, d.args) for d in fake.acts] == [("subscription.grace_take", ACTOR, {"profile": PROFILE})]
    assert fake.acts[0].idem.startswith(f"{USER_TG}:") and fake.acts[0].idem.endswith(".1")


async def test_a_grace_button_of_another_profile_does_not_reach_the_agent(fake, world):
    chat, _ = world
    await chat.press(GraceCB(action="take", ref=PROFILE + 100))
    assert _toasts(chat) == [texts.GRACE_STALE] and fake.acts == []


async def test_a_refused_grace_is_the_stale_toast_and_the_keyboard_goes(fake, world):
    fake.refuse("subscription.grace_take", "failed", {"why": "no_offer"})
    chat, _ = world
    await chat.press(GraceCB(action="take", ref=PROFILE))
    assert _toasts(chat) == [texts.GRACE_STALE]
    assert [(d.op, d.outcome) for d in fake.acts] == [("subscription.grace_take", "failed")]
    assert any(c.head.startswith("- markup off") for c in chat.calls), "клавиатура отсрочки осталась"


# ── добавление устройства ────────────────────────────────────────────────────

async def test_the_own_device_is_an_agent_action_and_its_config_is_checked_at_once(fake, world):
    chat, counting = world
    await chat.press(DeviceCB(action="add"))
    assert _trips(counting) == [("devices.count", "users.get")]
    number = await chat.say("Tablet")
    assert [(d.op, d.actor, d.idem, d.args) for d in fake.acts] == [
        ("devices.add", ACTOR, f"u{number}.1", {"profile": PROFILE, "name": "Tablet"})]
    assert _trips(counting)[-1] == ("configs.of_device", "traffic.month")
    assert texts.device_created("Tablet", 0).split("\n")[0] in _sent(chat)[-1]


async def test_a_device_for_a_friend_is_added_limited_and_handed_over_in_order(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="add"))
    await chat.press(DeviceCB(action="add_friend"))
    await chat.say("Pad")
    assert fake.acts == [], "устройство создано до выбора предела"
    await chat.press(PresetCB(kind="devlimit", ref=0, val=5))
    device = fake.samples["devices.add"].id
    assert [(d.op, d.actor, d.args) for d in fake.acts] == [
        ("devices.add", ACTOR, {"profile": PROFILE, "name": "Pad"}),
        ("traffic.limit_device_put", ACTOR, {"device": device, "limit": 5 * GB}),
        ("devices.handover", ACTOR, {"device": device})]
    keys = [d.idem for d in fake.acts]
    assert len({k.rsplit(".", 1)[0] for k in keys}) == 1 and [k.rsplit(".", 1)[1] for k in keys] == ["1", "2", "3"]
    assert any(CODE in body for body in _sent(chat)), "приглашение без кода"


async def test_no_limit_for_a_friend_puts_no_limit(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="add"))
    await chat.press(DeviceCB(action="add_friend"))
    await chat.say("Pad")
    await chat.press(PresetCB(kind="devlimit", ref=0, val=0))
    assert [d.op for d in fake.acts] == ["devices.add", "devices.handover"]


async def test_seats_gone_while_typing_is_the_exhausted_line_of_the_screen(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="add"))
    fake.refuse("devices.add", "failed", {"why": "no_seat"})
    fake.answer("devices.count", 3)
    await chat.say("Tablet")
    assert _sent(chat)[-1].startswith("⚠️ " + texts.limit_exhausted_line(3, 3))


async def test_a_spoken_add_refusal_is_the_line_of_the_registry(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="add"))
    fake.refuse("devices.add", "failed", {"why": "core", "via": "DUMMY"})
    await chat.say("Tablet")
    refused = tag(ApiError("failed", {"why": "core", "via": "DUMMY"}), "devices.add")
    assert _sent(chat)[-1].startswith(error_line(refused))


async def test_a_name_longer_than_the_contract_is_asked_again_without_an_action(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="add"))
    await chat.say("N" * (DEVICE_NAME_MAX + 1))
    assert texts.name_too_long(DEVICE_NAME_MAX) in _sent(chat)[-1] and fake.acts == []


async def test_the_add_button_with_no_seats_left_is_a_toast(fake, world):
    fake.answer("devices.count", 3)
    chat, _ = world
    await chat.press(DeviceCB(action="add"))
    assert _toasts(chat) == [texts.limit_exhausted_line(3, 3)] and fake.acts == []
    assert ui.Toast.no_profile not in _toasts(chat)
