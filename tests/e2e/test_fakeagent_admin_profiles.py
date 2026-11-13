"""Экраны профиля у администратора на подставном агенте: роутеры профилей и блокировок, макет Bot API,
хранилище бота во временном каталоге — без базы агента и службы хоста.

- «✏️ Изменить», приглашения к лимитам и периоду, продление, тумблер «уведомить», вопрос о снятии
  паузы, блокировка профиля — одна пачка чтений от нажавшего; продлению и лимиту устройств — со своим
  чтением сверх (остаток срока, занятые места);
- профиля нет или нажал не администратор — всплывашка «профиля нет», экрана нет;
- новое приглашение — действие агента от `telegram:<номер>` под ключом нажатия, отказ со словами —
  словами реестра отказов; вопрос об удалении — вторая пачка только при переданных устройствах;
- блокировка устройства — устройство, затем профиль владельца; служебный владелец — без владельца;
- шаги нового профиля до срока к агенту не ходят вовсе;
- профиль администратора отмечен ответом агента: имя в тексте — не ссылка, после ввода имени — туда,
  откуда правил (у него карточки нет).

Цена ошибки: экран, собранный не одной пачкой, показывает срок одного момента и трафик другого; действие
мимо агента — без прав и журнала; профиль администратора, принятый за чужой, — ссылка на несуществующую
карточку.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.devices.model import Parties, Party
from awgbot.agent.identity.model import BindingRef
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import BlockCB, ClientCB, Menu, PeriodCB, PresetCB
from awgbot.bot.handlers.admin import blockmenu
from awgbot.bot.handlers.admin import clients as clients_h
from awgbot.bot.store import Store
from awgbot.bot.texts.refusals import users as words
from awgbot.proto.types import Page
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import ADMIN_TG, CODE, DEVICE, PROFILE, SERVICE

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{ADMIN_TG}"
HOLDER = 21
THREE = ("users.get", "subscription.get", "traffic.month")
EXTEND = ("subscription.remaining", "subscription.extend_kinds")     # чтения экрана продления сверх вида
KINDS = ["day", "week", "month", "year"]                             # образец перечня видов у подставного агента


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


def _markup(chat: Chat):
    return [c.markup for c in chat.calls if c.markup is not None][-1]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _actors(fake: FakeAgent) -> set:
    return {s.actor for s in fake.calls if s.op != "access.whoami"}


# ── «✏️ Изменить» и приглашения к вводу ─────────────────────────────────────

async def test_the_edit_screen_is_one_batch_of_reads_from_the_presser(fake, world):
    chat, counting = world
    await chat.press(ClientCB(action="edit", client_id=PROFILE))
    assert _trips(counting) == [THREE] and _actors(fake) == {ACTOR} and fake.acts == []
    assert "Vera" in _sent(chat)[-1] and _markup(chat) == kb.client_edit_kb(PROFILE)


@pytest.mark.parametrize("name, data", [("denied", {"why": "role"}), ("failed", {"why": "no_profile"})])
@pytest.mark.parametrize("action", ["edit", "edit_name", "edit_limit", "edit_traffic", "edit_period", "extend",
                                    "ntf_cli_traffic", "resume_pause", "regen_invite", "delete"])
async def test_a_missing_profile_or_a_non_admin_is_a_toast_not_a_screen(fake, world, name, data, action):
    fake.refuse("users.get", name, data)
    chat, _ = world
    await chat.press(ClientCB(action=action, client_id=PROFILE))
    assert _toasts(chat) == [ui.Toast.no_profile] and _sent(chat) == [] and fake.acts == []


async def test_the_device_limit_prompt_reads_the_seats_in_the_same_batch(fake, world):
    fake.answer("devices.count", 2)
    chat, counting = world
    await chat.press(ClientCB(action="edit_limit", client_id=PROFILE))
    assert _trips(counting) == [THREE + ("devices.count",)]
    assert _markup(chat) == kb.devs_limit_kb(PROFILE, True)


async def test_the_notify_toggle_redraws_its_screen_in_one_batch(fake, world):
    chat, counting = world
    await chat.press(ClientCB(action="ntf_cli_devs", client_id=PROFILE))
    await chat.press(ClientCB(action="ntf_extend", client_id=PROFILE))
    assert _trips(counting) == [THREE + ("devices.count",), THREE + EXTEND]
    assert _markup(chat) == kb.period_kb("extend", PROFILE, kinds=KINDS, has_remainder=True, notify=True)
    await chat.press(ClientCB(action="ntf_cli_traffic", client_id=PROFILE))
    assert _markup(chat) == kb.traffic_limit_kb(PROFILE, False)    # тумблер один на все экраны: третье нажатие


async def test_the_name_prompt_of_the_admin_profile_returns_to_its_card_kind(fake, world):
    chat, _ = world
    await chat.press(ClientCB(action="edit_name", client_id=PROFILE))
    assert _markup(chat) == kb.cancel_input("edit", PROFILE)
    fake.answer("users.get", replace(fake.samples["users.get"], admin=True))
    await chat.press(ClientCB(action="edit_name", client_id=PROFILE))
    assert _markup(chat) == kb.cancel_input("cl", PROFILE)


# ── продление и снятие паузы ─────────────────────────────────────────────────

async def test_extend_reads_the_remainder_in_the_same_batch_and_turns_the_grace_debt_into_days(fake, world):
    fake.answer("subscription.get", replace(fake.samples["subscription.get"], grace_debt_s=3 * 86400 + 5))
    chat, counting = world
    await chat.press(ClientCB(action="extend", client_id=PROFILE))
    assert _trips(counting) == [THREE + EXTEND]
    assert _markup(chat) == kb.period_kb("extend", PROFILE, kinds=KINDS, keep=True, has_remainder=True, notify=True)
    assert "на 3 дн." in _sent(chat)[-1]                # долг в тексте — днями, из вида подписки
    fake.answer("subscription.remaining", 0)
    await chat.press(PeriodCB(kind="keep_tgl", ctx="extend", ref=PROFILE, keep=0))
    assert _markup(chat) == kb.period_kb("extend", PROFILE, kinds=KINDS, keep=False, has_remainder=False, notify=True)


async def test_the_extend_keyboard_draws_the_kinds_the_agent_gives_and_no_other(fake, world):
    # какой срок можно дать, решает агент: долг у подписки большой, а на клавиатуре — ровно его перечень
    fake.answer("subscription.get", replace(fake.samples["subscription.get"], grace_debt_s=40 * 86400))
    fake.answer("subscription.extend_kinds", ["year", "week"])
    chat, _ = world
    await chat.press(ClientCB(action="extend", client_id=PROFILE))
    markup = _markup(chat)
    assert markup == kb.period_kb("extend", PROFILE, kinds=["year", "week"], has_remainder=True, notify=True)
    periods = [PeriodCB.unpack(b.callback_data).kind for row in markup.inline_keyboard for b in row
               if b.callback_data.startswith(PeriodCB.__prefix__ + ":")]
    assert [k for k in periods if k != "keep_tgl"] == ["year", "week"]
    fake.answer("subscription.extend_kinds", [])
    await chat.press(ClientCB(action="ntf_extend", client_id=PROFILE))
    assert _markup(chat) == kb.period_kb("extend", PROFILE, kinds=[], has_remainder=True, notify=False)


async def test_an_open_admin_pause_shows_the_screen_of_a_subscription_without_an_end(fake, world):
    # конец на открытой приостановке пуст: текст экрана говорит «бессрочная», кнопок срока под ним нет
    fake.answer("subscription.get", replace(fake.samples["subscription.get"], end=None))
    chat, _ = world
    await chat.press(ClientCB(action="extend", client_id=PROFILE))
    assert _markup(chat) == kb.extend_forever_kb(PROFILE)


async def test_an_open_ended_subscription_is_not_extended(fake, world):
    fake.answer("subscription.get", replace(fake.samples["subscription.get"], end=None, kind="never"))
    chat, _ = world
    await chat.press(ClientCB(action="extend", client_id=PROFILE))
    assert _markup(chat) == kb.extend_forever_kb(PROFILE)


async def test_the_name_of_the_admin_profile_is_plain_text_and_others_link_to_their_card(fake, world):
    chat, _ = world
    await chat.press(ClientCB(action="extend", client_id=PROFILE))
    assert f"start=cl-{PROFILE}" in _sent(chat)[-1]
    fake.answer("users.get", replace(fake.samples["users.get"], admin=True))
    await chat.press(ClientCB(action="extend", client_id=PROFILE))
    assert "cl-" not in _sent(chat)[-1] and "Vera" in _sent(chat)[-1]


async def test_the_resume_question_is_asked_only_while_paused(fake, world):
    from awgbot.agent.subscription.model import Pause
    chat, counting = world
    await chat.press(ClientCB(action="resume_pause", client_id=PROFILE))
    assert _toasts(chat) == [ui.Toast.not_paused]
    paused = replace(fake.samples["subscription.get"],
                     pause=Pause(mode="user", since="2026-01-01T00:00:00+00:00", reserved_days=7, saved_end=None))
    fake.answer("subscription.get", paused)
    await chat.press(ClientCB(action="resume_pause", client_id=PROFILE))
    assert _trips(counting)[-1] == THREE and _markup(chat) == kb.resume_pause_kb(PROFILE, True)


# ── новое приглашение и вопрос об удалении ───────────────────────────────────

async def test_a_new_invite_is_an_agent_action_of_the_presser_under_the_key_of_the_press(fake, world):
    chat, _ = world
    await chat.press(ClientCB(action="regen_invite", client_id=PROFILE))
    assert [(d.op, d.actor, d.args, d.outcome) for d in fake.acts] == [
        ("users.invite", ACTOR, {"profile": PROFILE}, "ok")]
    assert fake.acts[0].idem.startswith(f"{ADMIN_TG}:") and fake.acts[0].idem.endswith(".1")
    assert any(CODE in body for body in _sent(chat)), "приглашение без кода"
    assert _markup(chat).inline_keyboard[-1][0].callback_data == ClientCB(action="open", client_id=PROFILE).pack()


@pytest.mark.parametrize("why", sorted(why for op, why in words.WORDS if op == "users.invite"))
async def test_a_refused_invite_is_a_toast_in_the_words_of_the_registry(fake, world, why):
    fake.refuse("users.invite", "failed", {"why": why})
    chat, _ = world
    await chat.press(ClientCB(action="regen_invite", client_id=PROFILE))
    assert _toasts(chat) == [words.WORDS[("users.invite", why)]] and _sent(chat) == []


async def test_the_delete_question_reads_the_holders_of_handed_devices_in_a_second_batch(fake, world):
    phone = fake.samples["devices.get"]
    lent = replace(phone, id=DEVICE + 1, name="Lent", holder=HOLDER)
    holder = Party(profile=HOLDER, name="Holder",
                   bindings=[BindingRef(provider="telegram", subject="7002", label="Holder", handle="")])
    owner = fake.samples["devices.parties"].owner
    fake.answer("devices.list", Page(items=(phone, lent)))
    fake.answer("devices.parties", lambda device: Parties(device=device, owner=owner, holder=holder))
    chat, counting = world
    await chat.press(ClientCB(action="delete", client_id=PROFILE))
    assert _trips(counting) == [THREE + ("devices.list",), ("devices.parties",)]
    assert "Holder" in _sent(chat)[-1] and "tg://user?id=7002" in _sent(chat)[-1]
    assert _markup(chat) == kb.client_delete_confirm(PROFILE)


async def test_the_delete_question_without_handed_devices_is_one_batch(fake, world):
    chat, counting = world
    await chat.press(ClientCB(action="delete", client_id=PROFILE))
    assert _trips(counting) == [THREE + ("devices.list",)]


# ── новый профиль до срока ───────────────────────────────────────────────────

async def test_the_new_profile_steps_before_the_period_do_not_go_to_the_agent(fake, world):
    chat, counting = world
    await chat.press(Menu(action="add_client"))
    await chat.say("Ksenia")
    await chat.press(PresetCB(kind="new_devs", val=3))
    await chat.press(PresetCB(kind="new_traffic", val=-1))
    await chat.say("70")
    assert _trips(counting) == [] and fake.acts == []
    assert _markup(chat) == kb.period_kb("create")


# ── блокировка ───────────────────────────────────────────────────────────────

async def test_the_profile_block_screen_is_one_batch(fake, world):
    chat, counting = world
    await chat.press(BlockCB(target="cli", action="menu_block", ref=PROFILE))
    assert _trips(counting) == [THREE]
    assert _markup(chat) == kb.block_kb("cli", PROFILE, pause=True, notify=True)


async def test_the_device_block_screen_reads_the_device_then_its_owner(fake, world):
    chat, counting = world
    await chat.press(BlockCB(target="dev", action="menu_block", ref=DEVICE, kind="silent"))
    assert _trips(counting) == ["devices.get", "users.get"]
    assert f"start=cl-{PROFILE}" in _sent(chat)[-1]
    assert _markup(chat) == kb.block_kb("dev", DEVICE, pause=None, notify=False)


async def test_a_device_without_a_profile_has_no_owner_and_a_missing_one_is_a_toast(fake, world):
    fake.answer("devices.get", replace(fake.samples["devices.get"], profile=SERVICE))
    fake.answer("users.get", replace(fake.samples["users.get"], id=SERVICE, service=True))
    chat, _ = world
    await chat.press(BlockCB(target="dev", action="menu_block", ref=DEVICE))
    assert "Vera" not in _sent(chat)[-1] and "Phone" in _sent(chat)[-1]
    fake.refuse("devices.get", "failed", {"why": "no_device"})
    await chat.press(BlockCB(target="dev", action="menu_block", ref=DEVICE))
    assert _toasts(chat) == [ui.Toast.no_device]
