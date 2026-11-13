"""Профили у администратора на подставном агенте — список, карточка и действия: создание, имя, места,
предел трафика, период, продление, снятие паузы, удаление, ручные блокировки.

- карточка — одна пачка чтений от нажавшего; вторая — только когда она нужна: стороны устройств,
  переданных другу, и профили владельцев переданных профилю устройств (разрешение на трафик через
  шлюзы — у них);
- список — перечень профилей вместе с записями на связи, затем сроки; служебного, держателей и профиля
  администратора в нём нет, порядок — по имени без учёта регистра латиницы;
- каждое действие — одна операция агента от `telegram:<номер>` под ключом события с аргументами экрана:
  тумблер «уведомить» — в `notify`/`owner` (профилю администратора — никогда), снятие ручных причин с
  профиля — одна операция с причинами кнопки, идёт ли приостановка администратора — дело агента;
- отказ со словами — словами реестра; профиля не стало — как прежде (запись молча или «профиля нет»);
- ввод, которого договор не примет (имя длиннее предела), — заранее, без обращения к агенту; какой
  срок продление даёт, решает агент — бот спрашивает его на каждое нажатие.

Цена ошибки: действие мимо агента — без прав и журнала; тумблер, не дошедший до операции, — сообщение
человеку, о котором администратор просил молчать; снятие блокировки на паузе двумя действиями — после
отказа второго подписка идёт, а профиль закрыт.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.devices.model import Parties, Party
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.subscription.model import Pause
from awgbot.bot import texts, ui
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import BlockCB, ClientCB, Menu, PeriodCB, PresetCB
from awgbot.bot.handlers.admin import blockmenu
from awgbot.bot.handlers.admin import clients as clients_h
from awgbot.bot.inputs import PROFILE_NAME_MAX
from awgbot.bot.store import Store
from awgbot.bot.texts.refusals import blocks as block_words
from awgbot.bot.texts.refusals import subscription as sub_words
from awgbot.proto.types import Page
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import ADMIN_TG, DEVICE, PROFILE

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{ADMIN_TG}"
GB = 1 << 30
CARD = ("users.get", "subscription.get", "traffic.month", "subscription.warned", "users.recipients",
        "devices.list", "traffic.of_devices", "traffic.online", "traffic.rf_shown", "devices.held", "routing.shown",
        "migration.state", "migration.profile_progress")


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
    return FakeAgent("client")


@pytest.fixture()
def world(fake, tmp_path):
    counting = Counting(fake)
    routers = (clients_h.router, blockmenu.router)
    for router in routers:
        router._parent_router = None                 # роутеры модульные: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(counting), *routers, role="admin", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, ADMIN_TG), counting


def _trips(counting: Counting) -> list:
    return [t for t in counting.trips if t != "access.whoami"]


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _acts(fake: FakeAgent) -> list[tuple[str, dict]]:
    return [(d.op, dict(d.args)) for d in fake.acts]


def _keyed_from_the_presser(fake: FakeAgent) -> bool:
    return bool(fake.acts) and all(d.actor == ACTOR and d.idem for d in fake.acts)


# ── список и карточка ────────────────────────────────────────────────────────

async def test_the_card_is_one_batch_of_reads_from_the_presser(fake, world):
    chat, counting = world
    await chat.press(ClientCB(action="open", client_id=PROFILE))
    assert _trips(counting) == [CARD] and fake.acts == []
    assert "Vera" in _sent(chat)[-1] and "5150" in _sent(chat)[-1], "имя профиля — без ссылки на его аккаунт"


async def test_the_card_reads_handed_sides_and_donors_in_a_second_batch(fake, world):
    phone = fake.samples["devices.get"]
    lent = replace(phone, id=DEVICE + 1, name="Lent", holder=21)
    held = replace(phone, id=DEVICE + 2, name="Held", profile=31)
    holder = Party(profile=21, name="Holder", bindings=[BindingRef(provider="telegram", subject="7002",
                                                                   label="Holder", handle="")])
    fake.answer("devices.list", Page(items=(phone, lent)))
    fake.answer("devices.held", [held])
    owner = fake.samples["devices.parties"].owner
    fake.answer("devices.parties", lambda device: Parties(device=device, owner=owner, holder=holder))
    chat, counting = world
    await chat.press(ClientCB(action="open", client_id=PROFILE))
    assert _trips(counting) == [CARD, ("devices.parties", "users.get")]
    markup = [c.markup for c in chat.calls if c.markup is not None][-1]
    assert any("Holder" in b.text for row in markup.inline_keyboard for b in row), "держатель не назван на кнопке"


async def test_a_missing_profile_card_is_a_toast(fake, world):
    fake.refuse("users.get", "failed", {"why": "no_profile"})
    chat, _ = world
    await chat.press(ClientCB(action="open", client_id=PROFILE))
    assert _toasts(chat) == [ui.Toast.no_profile] and _sent(chat) == []


async def test_the_list_holds_owners_only_by_name_and_counts_those_online(fake, world):
    owned = fake.samples["users.get"]
    zed = replace(owned, id=PROFILE + 1, name="zed")
    ann = replace(owned, id=PROFILE + 2, name="Ann")
    guest = replace(owned, id=PROFILE + 3, name="Guest", kind="guest")
    admin = fake.samples["users.admin"]
    fake.answer("users.list", Page(items=(admin, owned, zed, ann, guest)))
    chat, counting = world
    await chat.press(Menu(action="clients"))
    assert _trips(counting) == [("users.list", "traffic.online"), ("subscription.get",) * 3]
    labels = [b.text for row in chat.calls[-1].markup.inline_keyboard for b in row]
    assert [x.split(" ", 1)[1] for x in labels[:3]] == ["Ann", "Vera", "zed"]
    assert len(labels) == 4, labels                 # три профиля и «в меню»: ни администратора, ни держателя
    assert _sent(chat)[-1] == texts.profiles_header(3, 1)


# ── создание ─────────────────────────────────────────────────────────────────

async def _to_period(chat: Chat) -> None:
    await chat.press(Menu(action="add_client"))
    await chat.say("Ksenia")
    await chat.press(PresetCB(kind="new_devs", val=3))
    await chat.press(PresetCB(kind="new_traffic", val=70))


async def test_creation_is_one_action_with_the_period_and_the_limit(fake, world):
    chat, counting = world
    await _to_period(chat)
    await chat.press(PeriodCB(kind="month", ctx="create"))
    assert _acts(fake) == [("users.create", {"name": "Ksenia", "device_limit": 3, "kind": "month",
                                             "traffic_limit": 70 * GB})]
    assert _keyed_from_the_presser(fake)
    assert _trips(counting)[-1] == ("users.get", "subscription.get", "traffic.month"), "приглашение без профиля"


async def test_a_period_kind_outside_the_settings_is_refused_before_the_agent(fake, world):
    chat, _ = world
    await _to_period(chat)
    await chat.press(PeriodCB(kind="decade", ctx="create"))
    assert fake.acts == [] and len(_toasts(chat)) == 1


async def test_a_name_longer_than_the_contract_is_asked_again(fake, world):
    chat, counting = world
    await chat.press(Menu(action="add_client"))
    await chat.say("x" * (PROFILE_NAME_MAX + 1))
    assert _trips(counting) == [] and str(PROFILE_NAME_MAX) in _sent(chat)[-1]


def test_the_name_limit_is_the_limit_of_the_contract():
    import typing
    from awgbot.agent.users.model import Name
    from awgbot.proto.types import Max
    assert [m.n for m in typing.get_args(Name)[1:] if isinstance(m, Max)] == [PROFILE_NAME_MAX]


# ── имя, места, предел, период ───────────────────────────────────────────────

async def test_the_rename_is_an_action_and_a_long_name_is_asked_again(fake, world):
    chat, _ = world
    await chat.press(ClientCB(action="edit_name", client_id=PROFILE))
    await chat.say("y" * (PROFILE_NAME_MAX + 1))
    assert fake.acts == []
    await chat.say("Vera2")
    assert _acts(fake) == [("users.name_put", {"profile": PROFILE, "name": "Vera2"})] and _keyed_from_the_presser(fake)


@pytest.mark.parametrize("toggled, notify", [(False, True), (True, False)])
async def test_the_seats_preset_counts_then_writes_with_the_toggle(fake, world, toggled, notify):
    chat, counting = world
    await chat.press(ClientCB(action="edit_limit", client_id=PROFILE))
    if toggled:
        await chat.press(ClientCB(action="ntf_cli_devs", client_id=PROFILE))
    await chat.press(PresetCB(kind="cli_devs", ref=PROFILE, val=5))
    assert _acts(fake) == [("users.limit_put", {"profile": PROFILE, "device_limit": 5, "notify": notify})]
    assert "devices.count" in _trips(counting)


async def test_the_traffic_preset_writes_and_the_admin_profile_refusal_is_quiet(fake, world):
    fake.refuse("traffic.limit_profile_put", "failed", {"why": "admin_profile"})
    chat, _ = world
    await chat.press(PresetCB(kind="cli_traffic", ref=PROFILE, val=100))
    assert _acts(fake) == [("traffic.limit_profile_put", {"profile": PROFILE, "limit": 100 * GB, "notify": True})]
    assert _toasts(chat) == [] and _sent(chat), "отказ профилю администратора — итог как прежде"


@pytest.mark.parametrize("admin, owner", [(False, True), (True, False)])
async def test_the_period_is_written_as_is_and_the_admin_profile_is_never_told(fake, world, admin, owner):
    fake.answer("users.get", replace(fake.samples["users.get"], admin=admin))
    chat, _ = world
    await chat.press(ClientCB(action="edit_period", client_id=PROFILE))
    await chat.say("-")
    await chat.say("0")
    [(op, args)] = _acts(fake)
    assert op == "subscription.dates_put" and (args["end"], args["owner"], args["changed"]) == (None, owner, True)


async def test_a_refused_period_is_the_words_of_the_registry_in_the_note(fake, world):
    fake.refuse("subscription.dates_put", "failed", {"why": "no_profile"})
    chat, _ = world
    await chat.press(ClientCB(action="edit_period", client_id=PROFILE))
    await chat.say("-")
    await chat.say("0")
    assert any(sub_words.WORDS[("subscription.dates_put", "no_profile")] in body for body in _sent(chat))


# ── продление и снятие паузы ─────────────────────────────────────────────────

@pytest.mark.parametrize("toggled, owner", [(False, True), (True, False)])
async def test_extension_is_an_action_with_the_toggle_for_the_owner(fake, world, toggled, owner):
    chat, _ = world
    await chat.press(ClientCB(action="extend", client_id=PROFILE))
    if toggled:
        await chat.press(ClientCB(action="ntf_extend", client_id=PROFILE))
    await chat.press(PeriodCB(kind="month", ctx="extend", ref=PROFILE, keep=1))
    assert _acts(fake) == [("subscription.extend", {"profile": PROFILE, "kind": "month", "keep_remainder": True,
                                                    "owner": owner})]
    assert _keyed_from_the_presser(fake)


async def test_a_refused_extension_is_a_toast_in_the_words_of_the_registry(fake, world):
    fake.refuse("subscription.extend", "failed", {"why": "no_profile"})
    chat, _ = world
    await chat.press(PeriodCB(kind="month", ctx="extend", ref=PROFILE, keep=1))
    assert _toasts(chat) == [sub_words.WORDS[("subscription.extend", "no_profile")]]


@pytest.mark.parametrize("data, words", [
    ({"why": "unlimited"}, texts.EXTEND_FOREVER_TOAST),
    ({"why": "forever"}, ui.Toast.stale),
    ({"why": "debt", "days": 14}, ui.Toast.stale),
    ({"why": "kind", "kind": "week"}, sub_words.WORDS[("subscription.extend", "kind")]({"kind": "week"})),
])
async def test_a_period_the_agent_does_not_give_is_a_toast_and_the_bot_asks_the_agent_every_time(fake, world, data,
                                                                                               words):
    # своих проверок срока у бота нет: любое нажатие — операция агента, слова — по его отказу
    fake.refuse("subscription.extend", "failed", data)
    chat, _ = world
    await chat.press(PeriodCB(kind="never" if data["why"] == "forever" else "week", ctx="extend", ref=PROFILE,
                              keep=1))
    assert _toasts(chat) == [words] and _sent(chat) == []
    assert [s.op for s in fake.calls if s.op == "subscription.extend"] == ["subscription.extend"]


async def test_a_refused_period_leaves_the_toggles_of_the_extend_screen_alive(fake, world):
    # после «этот срок не даётся» экран продления остаётся открытым: «не уведомлять» и «из истекающих» живы
    chat, _ = world
    await chat.press(ClientCB(action="extend_exp", client_id=PROFILE))
    await chat.press(ClientCB(action="ntf_extend", client_id=PROFILE))
    fake.refuse("subscription.extend", "failed", {"why": "debt", "days": 14})
    await chat.press(PeriodCB(kind="week", ctx="extend", ref=PROFILE, keep=1))
    fake.answer("subscription.extend", fake.samples["subscription.extend"])
    await chat.press(PeriodCB(kind="month", ctx="extend", ref=PROFILE, keep=1))
    assert _acts(fake)[-1] == ("subscription.extend", {"profile": PROFILE, "kind": "month", "keep_remainder": True,
                                                       "owner": False})


async def test_lifting_a_pause_is_an_admin_action_and_a_missing_pause_is_a_toast(fake, world):
    chat, _ = world
    await chat.press(ClientCB(action="resume_pause_yes", client_id=PROFILE))
    assert _acts(fake) == [("subscription.resume", {"profile": PROFILE, "by": "admin", "owner": True})]
    fake.refuse("subscription.resume", "failed", {"why": "not_paused"})
    await chat.press(ClientCB(action="resume_pause_yes", client_id=PROFILE))
    assert ui.Toast.not_paused in _toasts(chat)


# ── удаление ─────────────────────────────────────────────────────────────────

async def test_deletion_is_one_action_and_a_partial_one_names_what_stayed(fake, world):
    chat, counting = world
    await chat.press(ClientCB(action="delete_yes", client_id=PROFILE))
    assert _acts(fake) == [("users.remove", {"profile": PROFILE})] and _keyed_from_the_presser(fake)
    fake.answer("users.remove", replace(fake.samples["users.remove"], done=False, kept=[DEVICE]))
    await chat.press(ClientCB(action="delete_yes", client_id=PROFILE))
    assert _trips(counting)[-1] == ("devices.get",) and "Phone" in _sent(chat)[-1]


async def test_the_admin_profile_is_not_deleted(fake, world):
    fake.answer("users.get", replace(fake.samples["users.get"], admin=True))
    chat, _ = world
    await chat.press(ClientCB(action="delete_yes", client_id=PROFILE))
    assert fake.acts == [] and len(_toasts(chat)) == 1


# ── блокировки ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, days, reason, pause", [("notified", 0, "admin_notified", 0),
                                                       ("silent", -1, "admin_silent", None)])
async def test_the_profile_block_is_an_action_with_the_toggles(fake, world, kind, days, reason, pause):
    chat, _ = world
    await chat.press(BlockCB(target="cli", action="block", ref=PROFILE, kind=kind, days=days))
    assert _acts(fake) == [("blocks.profile_block", {"profile": PROFILE, "reason": reason,
                                                     "notify": kind == "notified", "pause": pause})]


async def test_a_gateway_device_block_is_refused_in_words(fake, world):
    fake.refuse("blocks.device_block", "failed", {"why": "gateway"})
    chat, _ = world
    await chat.press(BlockCB(target="dev", action="block", ref=DEVICE, kind="notified"))
    assert _toasts(chat) == [block_words.WORDS[("blocks.device_block", "gateway")]]


@pytest.mark.parametrize("mode", ["admin_open", "admin_fixed", "user", None])
async def test_unblocking_a_profile_is_one_action_whatever_the_pause(fake, world, mode):
    """Приостановку администратора снимает сам агент в той же операции: бот её не ищет и не снимает."""
    fake.answer("users.get", replace(fake.samples["users.get"], blocked=["admin_notified"]))
    if mode is not None:
        pause = Pause(mode=mode, since="2026-01-01T00:00:00+00:00", reserved_days=0, saved_end=None)
        fake.answer("subscription.get", replace(fake.samples["subscription.get"], pause=pause))
    chat, _ = world
    await chat.press(BlockCB(target="cli", action="menu_unblock", ref=PROFILE))
    assert _acts(fake) == [("blocks.profile_unblock", {"profile": PROFILE, "reasons": ["admin_notified"]})]
    assert _keyed_from_the_presser(fake)


@pytest.mark.parametrize("kind, reasons", [("all", ["admin_silent", "admin_notified"]), ("silent", ["admin_silent"]),
                                           ("notified", ["admin_notified"])])
async def test_the_unblock_button_names_its_reasons_in_one_action(fake, world, kind, reasons):
    """«🔓 Снять все» — одно действие с обеими причинами, а не действие на причину."""
    fake.answer("users.get", replace(fake.samples["users.get"], blocked=["admin_silent", "admin_notified"]))
    chat, _ = world
    await chat.press(BlockCB(target="cli", action="unblock", ref=PROFILE, kind=kind))
    assert _acts(fake) == [("blocks.profile_unblock", {"profile": PROFILE, "reasons": reasons})]


async def test_a_vanished_profile_unblock_does_nothing_quietly(fake, world):
    fake.refuse("blocks.profile_unblock", "failed", {"why": "no_profile"})
    chat, _ = world
    await chat.press(BlockCB(target="cli", action="unblock", ref=PROFILE, kind="notified"))
    assert [(d.op, d.outcome) for d in fake.acts] == [("blocks.profile_unblock", "failed")]


async def test_a_device_unblock_takes_off_only_the_chosen_reason(fake, world):
    fake.answer("devices.get", replace(fake.samples["devices.get"], blocked=["admin_silent", "user"]))
    chat, _ = world
    await chat.press(BlockCB(target="dev", action="unblock", ref=DEVICE, kind="user"))
    assert _acts(fake) == [("blocks.device_unblock", {"device": DEVICE, "reason": "user", "notify": True})]


async def test_a_vanished_profile_block_does_nothing_quietly(fake, world):
    fake.refuse("blocks.profile_block", "failed", {"why": "no_profile"})
    chat, _ = world
    await chat.press(BlockCB(target="cli", action="block", ref=PROFILE, kind="silent", days=-1))
    assert [d.outcome for d in fake.acts] == ["failed"]
    assert not [c for c in chat.calls if c.head.startswith("~!")], "отказ без слов — тревожной всплывашкой"
