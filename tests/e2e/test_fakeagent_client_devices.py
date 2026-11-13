"""«📱 Устройства» пользователя на подставном агенте: обработчики роутера пользователя, макет Bot API,
хранилище бота во временном каталоге — без базы агента и службы хоста.

- список — одна пачка чтений, пока нет переданных и удерживаемых устройств; с ними — вторая пачка
  (стороны и расход чужих); все чтения — от нажавшего;
- карточка — одна пачка; чужое или несуществующее устройство — всплывашка «устройства нет»;
- имя, код передачи, его перевыпуск, предел трафика — действия агента от `telegram:<номер>` под
  ключом события; отказ со словами — словами реестра отказов, без слов — действия на экране нет;
- проверка «своё» — на устройстве из ответа агента: удерживаемое не переименовать и не передать;
- предел выше лимита профиля-владельца — отказ без обращения к агенту;
- выдача ссылки — конфиг у агента, отказ модуля конфигов — строкой под главной.

Цена ошибки: экран, собранный не одной пачкой, показывает устройство, которого уже нет; действие
мимо агента или не от нажавшего — без прав и журнала; удерживаемое, принятое за своё, —
держатель переименовывает чужое.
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
from awgbot.bot.callbacks import DeviceCB, Menu, PresetCB
from awgbot.bot.handlers import client as client_h
from awgbot.bot.store import Store
from awgbot.bot.texts.refusals import devices as words
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Page
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import CODE, DEVICE, PROFILE, USER, USER_TG

pytestmark = pytest.mark.e2e

GB = 1 << 30
ACTOR = f"telegram:{USER_TG}"
DONOR, LENT, HELD, HOLDER = 9, 12, 13, 21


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


def _party(profile: int, name: str, subject: int) -> Party:
    return Party(profile=profile, name=name,
                 bindings=[BindingRef(provider="telegram", subject=str(subject), label=name, handle="")])


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=ACTOR, participant=USER, roles=["user"], profile=PROFILE, holder=None,
                                      held=[], name="Vera"))
    phone = agent.samples["devices.get"]
    agent.answer("devices.rename", lambda device, name: replace(phone, id=device, name=name))
    return agent


@pytest.fixture()
def world(fake, tmp_path):
    counting = Counting(fake)
    router = client_h.router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(counting), router, role="client", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, USER_TG), counting


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _labels(chat: Chat) -> list[str]:
    """Подписи кнопок последнего экрана с клавиатурой."""
    markup = [c.markup for c in chat.calls if c.markup is not None][-1]
    return [b.text for row in markup.inline_keyboard for b in row]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _ops(fake: FakeAgent) -> list[tuple[str, str | None]]:
    return [(s.op, s.actor) for s in fake.calls if s.op != "access.whoami"]


def _with_lent_and_held(fake: FakeAgent) -> None:
    """Своё «Phone», своё переданное держателю «Lent» и удерживаемое от донора «Held»."""
    phone = fake.samples["devices.get"]
    lent = replace(phone, id=LENT, name="Lent", holder=HOLDER)
    held = replace(phone, id=HELD, name="Held", profile=DONOR, holder=PROFILE)
    fake.answer("devices.list", Page(items=(phone, lent)))
    fake.answer("devices.held", [held])
    fake.answer("devices.parties", lambda device: Parties(
        device=device, owner=_party(DONOR, "Donor", 7001) if device == HELD else _party(PROFILE, "Vera", USER_TG),
        holder=_party(HOLDER, "Holder", 7002) if device == LENT else _party(PROFILE, "Vera", USER_TG)))


# ── список ───────────────────────────────────────────────────────────────────

async def test_the_device_list_is_one_batch_of_reads_from_the_presser(fake, world):
    chat, counting = world
    await chat.press(Menu(action="devices"))
    trips = [t for t in counting.trips if t != "access.whoami"]
    assert trips == [("devices.list", "devices.held", "devices.count", "users.get", "traffic.of_devices")]
    assert {actor for _op, actor in _ops(fake)} == {ACTOR} and fake.acts == []
    assert any("Phone" in label for label in _labels(chat))


async def test_handed_and_held_devices_take_a_second_batch_for_their_sides(fake, world):
    _with_lent_and_held(fake)
    chat, counting = world
    await chat.press(Menu(action="devices"))
    trips = [t for t in counting.trips if t != "access.whoami"]
    assert trips[1] == ("devices.parties", "devices.parties", "traffic.of_device") and len(trips) == 2
    labels = _labels(chat)
    assert any("Holder" in t and "Lent" in t for t in labels), labels          # держатель переданного — на кнопке
    assert any("Donor" in t and "Held" in t for t in labels), labels           # владелец удерживаемого — тоже


# ── карточка ─────────────────────────────────────────────────────────────────

async def test_the_card_is_one_batch(fake, world):
    chat, counting = world
    await chat.press(DeviceCB(action="open", device_id=DEVICE))
    trips = [t for t in counting.trips if t != "access.whoami"]
    assert trips == [("devices.get", "traffic.of_device", "devices.parties", "traffic.owner_limit")]
    assert "Phone" in _sent(chat)[-1]


@pytest.mark.parametrize("name, data", [("denied", {"why": "owner"}), ("failed", {"why": "no_device"})])
async def test_a_foreign_or_missing_device_is_a_toast_not_a_card(fake, world, name, data):
    fake.refuse("devices.get", name, data)
    chat, _ = world
    await chat.press(DeviceCB(action="open", device_id=DEVICE))
    assert _toasts(chat) == [ui.Toast.no_device] and _sent(chat) == []


# ── имя ──────────────────────────────────────────────────────────────────────

async def test_rename_is_an_agent_action_of_the_presser_under_the_key_of_the_message(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="edit_name", device_id=DEVICE))
    number = await chat.say("Tablet")
    assert [(d.op, d.actor, d.idem, d.args) for d in fake.acts] == [
        ("devices.rename", ACTOR, f"u{number}.1", {"device": DEVICE, "name": "Tablet"})]
    assert texts.name_note("Phone", "Tablet") in _sent(chat)[-1]


async def test_a_name_longer_than_the_contract_takes_is_asked_again_without_an_action(fake, world):
    from typing import get_args

    from awgbot.agent.devices.model import Name
    from awgbot.bot.inputs import DEVICE_NAME_MAX
    from awgbot.proto.types import Max
    assert [m.n for m in get_args(Name)[1:] if isinstance(m, Max)] == [DEVICE_NAME_MAX]
    chat, _ = world
    await chat.press(DeviceCB(action="edit_name", device_id=DEVICE))
    await chat.say("N" * (DEVICE_NAME_MAX + 1))
    assert texts.name_too_long(DEVICE_NAME_MAX) in _sent(chat)[-1] and not fake.acts
    await chat.say("N" * DEVICE_NAME_MAX)
    assert [d.args["name"] for d in fake.acts] == ["N" * DEVICE_NAME_MAX]


async def test_a_refused_rename_says_the_words_of_the_registry(fake, world):
    fake.refuse("devices.rename", "failed", {"why": "no_device"})
    chat, _ = world
    await chat.press(DeviceCB(action="edit_name", device_id=DEVICE))
    await chat.say("Tablet")
    assert words.NOT_FOUND in _sent(chat)[-1]
    assert [(d.op, d.outcome) for d in fake.acts] == [("devices.rename", "failed")]


async def test_a_held_device_is_not_renamed_nor_handed_on(fake, world):
    held = replace(fake.samples["devices.get"], profile=DONOR, holder=PROFILE)
    fake.answer("devices.get", held)
    chat, _ = world
    for action in ("edit_name", "transfer", "transfer_yes", "reinvite", "edit_traffic"):
        await chat.press(DeviceCB(action=action, device_id=DEVICE))
    assert _toasts(chat) == [ui.Toast.no_device] * 5 and fake.acts == []


# ── передача другу ───────────────────────────────────────────────────────────

async def test_handover_issues_the_code_under_the_key_of_the_press_and_sends_the_invite(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="transfer_yes", device_id=DEVICE))
    assert [(d.op, d.actor, d.args) for d in fake.acts] == [("devices.handover", ACTOR, {"device": DEVICE})]
    assert fake.acts[0].idem.startswith(f"{USER_TG}:1:") and fake.acts[0].idem.endswith(".1")
    assert any(CODE in body for body in _sent(chat)), "приглашение без кода"


async def test_reinvite_regenerates_the_code_and_a_refusal_is_a_toast_in_words(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="reinvite", device_id=DEVICE))
    assert [d.op for d in fake.acts] == ["devices.handover_regenerate"]
    fake.refuse("devices.handover_regenerate", "failed", {"why": "no_handover"})
    await chat.press(DeviceCB(action="reinvite", device_id=DEVICE))
    assert _toasts(chat)[-1] == words.WORDS[("devices.handover_regenerate", "no_handover")]


# ── предел трафика ───────────────────────────────────────────────────────────

async def test_a_preset_puts_the_device_limit_and_redraws_the_card_with_the_note(fake, world):
    chat, _ = world
    await chat.press(PresetCB(kind="devlimit", ref=DEVICE, val=10))
    assert [(d.op, d.actor, d.args) for d in fake.acts] == [
        ("traffic.limit_device_put", ACTOR, {"device": DEVICE, "limit": 10 * GB})]
    assert texts.limit_note(0, 10 * GB, 0) in _sent(chat)[-1]


async def test_a_limit_above_the_owner_profile_is_refused_without_the_agent(fake, world):
    fake.answer("traffic.owner_limit", 5 * GB)
    chat, _ = world
    await chat.press(PresetCB(kind="devlimit", ref=DEVICE, val=10))
    assert _toasts(chat) == [texts.device_limit_over(5 * GB)] and fake.acts == []


# ── выдача ───────────────────────────────────────────────────────────────────

async def test_the_link_comes_from_the_config_module(fake, world):
    chat, _ = world
    await chat.press(DeviceCB(action="gen_link", device_id=DEVICE))
    assert ("configs.of_device", ACTOR) in _ops(fake)
    assert any(fake.samples["configs.of_device"].vpn in body for body in _sent(chat))


async def test_a_refused_config_is_a_line_in_the_words_of_the_registry(fake, world):
    fake.refuse("configs.of_device", "failed", {"why": "no_device"})
    chat, _ = world
    await chat.press(DeviceCB(action="gen_link", device_id=DEVICE))
    refused = tag(ApiError("failed", {"why": "no_device"}), "configs.of_device")
    assert texts.issue_failed(refused) in _sent(chat)
