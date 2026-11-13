"""Устройства администратора на подставном агенте: «📱 Мои устройства», карточка любого устройства,
лимит, имя, своё новое устройство, вопросы переноса и удаления — без базы агента и службы хоста.

- «📱 Мои устройства» — одна пачка чтений своего профиля из ответа «кто я»;
- карточка — две пачки (устройство, расход, стороны, предел владельца, показ трафика через шлюзы;
  затем профиль-владелец и переданные ему), третья — только для держателя, когда трафика через
  шлюзы не было, учёт включён, а свой флаг не разрешает: разрешение — у владельца переданных;
- несуществующее устройство — всплывашка «устройства нет»;
- предел выше предела профиля-владельца — отказ без обращения к агенту; агент отказал тем же
  правилом (профиль понизили между экраном и нажатием) — те же слова; то же у пользователя;
- имя и новое своё устройство — действия агента от нажавшего под ключом события; имя длиннее
  договора — переспрос без действия; отказ добавления — словами реестра строкой экрана;
- перенос: в выбор идут профили-владельцы, кроме нынешнего, по имени.

Цена ошибки: экран из разных снимков — карточка устройства, которого уже нет; предел выше профиля,
который бот пропустил, — обещание, которое профиль не даст; действие мимо агента — без журнала.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.traffic.model import OVER_PROFILE, RfShown
from awgbot.bot import texts, ui
from awgbot.bot.agent import AgentClient
from awgbot.bot.agent.refusal import tag
from awgbot.bot.callbacks import AdminSelfCB, ClientCB, DelDeviceCB, DeviceCB, Menu, PresetCB, ReassignCB
from awgbot.bot.errors import error_line
from awgbot.bot.handlers import client as client_h
from awgbot.bot.handlers.admin import devcards, selfops
from awgbot.bot.store import Store
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Page
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import ADMIN, ADMIN_TG, DEVICE, PROFILE, USER, USER_TG

pytestmark = pytest.mark.e2e

GB = 1 << 30
ACTOR = f"telegram:{ADMIN_TG}"
OWN = 1                                  # профиль администратора (образец users.admin)
DONOR = 9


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
    agent.answer("access.whoami", Who(actor=ACTOR, participant=ADMIN, roles=["admin"], profile=OWN, holder=None,
                                      held=[], name="Admin"))
    phone = agent.samples["devices.get"]
    agent.answer("devices.rename", lambda device, name: replace(phone, id=device, name=name))
    agent.answer("devices.add", lambda profile, name, notify=False: replace(phone, id=DEVICE + 1, profile=profile,
                                                                           name=name))
    return agent


def _world(fake, tmp_path, *routers, role="admin"):
    counting = Counting(fake)
    for router in routers:
        router._parent_router = None                 # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(counting), *routers, role=role, store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, ADMIN_TG if role == "admin" else USER_TG), counting


@pytest.fixture()
def world(fake, tmp_path):
    return _world(fake, tmp_path, devcards.router, selfops.router)


def _trips(counting) -> list:
    return [t for t in counting.trips if t != "access.whoami"]


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _buttons(chat: Chat) -> list[str]:
    """Данные кнопок последнего экрана с клавиатурой."""
    markup = [c.markup for c in chat.calls if c.markup is not None][-1]
    return [b.callback_data or "" for row in markup.inline_keyboard for b in row]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


# ── мои устройства ───────────────────────────────────────────────────────────

async def test_my_devices_are_one_batch_of_the_own_profile_from_the_presser(fake, world):
    chat, counting = world
    await chat.press(Menu(action="devices"))
    assert _trips(counting) == [("devices.list", "devices.held", "devices.count", "users.get", "traffic.of_devices")]
    lists = [s for s in fake.calls if s.op == "devices.list"]
    assert [(s.actor, s.args["profile"]) for s in lists] == [(ACTOR, OWN)]
    assert DeviceCB(action="open", device_id=DEVICE).pack() in _buttons(chat) and fake.acts == []


# ── карточка ─────────────────────────────────────────────────────────────────

async def test_the_card_is_two_batches_and_leads_back_to_the_owner_profile(fake, world):
    chat, counting = world
    await chat.press(DeviceCB(action="open", device_id=DEVICE))
    assert _trips(counting) == [
        ("devices.get", "traffic.of_device", "devices.parties", "traffic.owner_limit", "traffic.rf_shown"),
        ("users.get", "devices.held")]
    buttons = _buttons(chat)
    assert DeviceCB(action="reassign", device_id=DEVICE).pack() in buttons      # набор администратора
    assert buttons[-1] == ClientCB(action="open", client_id=PROFILE).pack(), buttons


async def test_a_missing_device_is_a_toast(fake, world):
    fake.refuse("devices.get", "failed", {"why": "no_device"})
    chat, _ = world
    await chat.press(DeviceCB(action="open", device_id=DEVICE))
    assert _toasts(chat) == [ui.Toast.no_device] and _sent(chat) == []


async def test_the_donor_profile_is_read_only_when_nothing_else_decides(fake, world):
    """Учёт включён, трафика не было, у владельца флага нет, но он держит устройство донора."""
    fake.answer("traffic.rf_shown", RfShown(enabled=True, visible=True, error=""))
    phone = fake.samples["devices.get"]
    fake.answer("devices.held", [replace(phone, id=DEVICE + 5, profile=DONOR, holder=PROFILE)])
    chat, counting = world
    await chat.press(DeviceCB(action="open", device_id=DEVICE))
    assert _trips(counting)[2:] == [("users.get",)]
    assert [s.args["profile"] for s in fake.calls if s.op == "users.get"] == [PROFILE, DONOR]
    owner = fake.samples["users.get"]
    fake.answer("users.get", replace(owner, routing=True))
    counting.trips.clear()
    await chat.press(DeviceCB(action="open", device_id=DEVICE))
    assert len(_trips(counting)) == 2, "флаг владельца решает — профиль донора не нужен"


# ── лимит ────────────────────────────────────────────────────────────────────

async def test_a_limit_above_the_owner_profile_is_refused_without_the_agent(fake, world):
    fake.answer("traffic.owner_limit", 5 * GB)
    chat, _ = world
    await chat.press(PresetCB(kind="devlimit", ref=DEVICE, val=10))
    assert _toasts(chat) == [texts.device_limit_over(5 * GB)] and fake.acts == []


async def test_the_agent_refusal_of_the_same_rule_says_the_same_words(fake, world):
    fake.refuse("traffic.limit_device_put", "failed", {"why": OVER_PROFILE, "limit": 3 * GB})
    chat, _ = world
    await chat.press(PresetCB(kind="devlimit", ref=DEVICE, val=10))
    assert _toasts(chat) == [texts.device_limit_over(3 * GB)]
    assert [(d.op, d.actor, d.outcome) for d in fake.acts] == [("traffic.limit_device_put", ACTOR, "failed")]


async def test_a_preset_puts_the_limit_from_the_presser_and_redraws_the_card(fake, world):
    chat, _ = world
    await chat.press(PresetCB(kind="devlimit", ref=DEVICE, val=10))
    assert [(d.op, d.actor, d.args) for d in fake.acts] == [
        ("traffic.limit_device_put", ACTOR, {"device": DEVICE, "limit": 10 * GB})]
    assert texts.limit_note(0, 10 * GB, 0) in _sent(chat)[-1]


async def test_the_user_hears_the_same_words_on_the_agent_refusal(fake, tmp_path):
    fake.answer("access.whoami", Who(actor=f"telegram:{USER_TG}", participant=USER, roles=["user"], profile=PROFILE,
                                     holder=None, held=[], name="Vera"))
    fake.refuse("traffic.limit_device_put", "failed", {"why": OVER_PROFILE, "limit": 2 * GB})
    chat, _ = _world(fake, tmp_path, client_h.router, role="client")
    await chat.press(PresetCB(kind="devlimit", ref=DEVICE, val=10))
    assert _toasts(chat) == [texts.device_limit_over(2 * GB)]


# ── имя ──────────────────────────────────────────────────────────────────────

async def test_rename_is_an_agent_action_of_the_presser_and_a_long_name_is_asked_again(fake, world):
    from awgbot.bot.inputs import DEVICE_NAME_MAX
    chat, _ = world
    await chat.press(DeviceCB(action="edit_name", device_id=DEVICE))
    await chat.say("N" * (DEVICE_NAME_MAX + 1))
    assert texts.name_too_long(DEVICE_NAME_MAX) in _sent(chat)[-1] and not fake.acts
    number = await chat.say("Tablet")
    assert [(d.op, d.actor, d.idem, d.args) for d in fake.acts] == [
        ("devices.rename", ACTOR, f"u{number}.1", {"device": DEVICE, "name": "Tablet"})]
    assert texts.name_note("Phone", "Tablet") in _sent(chat)[-1]


# ── своё новое устройство ────────────────────────────────────────────────────

async def test_an_own_device_is_added_by_the_agent_into_the_own_profile(fake, world):
    chat, _ = world
    await chat.press(AdminSelfCB(action="add"))
    number = await chat.say("iPad")
    assert [(d.op, d.actor, d.idem, d.args) for d in fake.acts] == [
        ("devices.add", ACTOR, f"u{number}.1", {"profile": OWN, "name": "iPad"})]
    assert texts.device_created("iPad", 0) in _sent(chat)[-1]


async def test_a_refused_add_is_a_line_in_the_words_of_the_registry(fake, world):
    fake.refuse("devices.add", "failed", {"why": "no_seat"})
    chat, _ = world
    await chat.press(AdminSelfCB(action="add"))
    await chat.say("iPad")
    refused = tag(ApiError("failed", {"why": "no_seat"}), "devices.add")
    assert error_line(refused) in _sent(chat)[-1]


async def test_a_full_own_profile_refuses_before_the_name(fake, world):
    fake.answer("devices.count", 5)                  # образец профиля администратора — пять мест
    fake.answer("users.get", fake.samples["users.admin"])
    chat, _ = world
    await chat.press(AdminSelfCB(action="add"))
    assert _toasts(chat) == [texts.limit_reached_line(5, 5)] and fake.acts == []


# ── перенос и удаление ───────────────────────────────────────────────────────

async def test_reassign_offers_owner_profiles_but_the_current_one_by_name(fake, world):
    owner = fake.samples["users.get"]
    guest = replace(owner, id=30, name="Holder", kind="guest")
    fake.answer("users.list", lambda after, limit: Page(items=(
        replace(owner, id=21, name="borya"), replace(owner, id=20, name="Anna"), owner, guest)))
    chat, _ = world
    await chat.press(DeviceCB(action="reassign", device_id=DEVICE))
    offered = [b for b in _buttons(chat) if b.startswith(ReassignCB.__prefix__)]
    assert offered == [ReassignCB(device_id=DEVICE, client_id=c, stage="go").pack() for c in (20, 21)]


async def test_delete_ask_reads_the_device_its_owner_and_seats(fake, world):
    chat, counting = world
    await chat.press(DelDeviceCB(device_id=DEVICE))
    assert _trips(counting) == [("devices.get", "devices.parties"), ("users.get", "devices.count")]
    assert DelDeviceCB(device_id=DEVICE, stage="confirm").pack() in _buttons(chat) and fake.acts == []
