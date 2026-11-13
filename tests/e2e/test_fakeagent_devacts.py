"""Действия с устройствами и паузой на подставном агенте: новое устройство профилю и место под него,
перенос и удаление у администратора; удаление, своя блокировка, постановка и снятие паузы у
пользователя — без базы агента и службы хоста.

- место под новое устройство: «➕ Слот и добавить» до ввода имени ничего не пишет — ни действия, ни
  слова; приглашение показывает места, какими они станут; место добавляет агент вместе с устройством;
- новое устройство: одно действие агента `devices.add(…, notify=True, add_slot=True)` — владельцу о месте
  и об устройстве говорит агент, бот не пишет никому; имя длиннее договора — переспрос без действия;
  мест уже нет — строка гонки;
- перенос: есть место — `devices.move(…, notify=True)` (сторонам говорит агент, бот не пишет никому);
  мест нет — вопрос о месте без действия; отказ — всплывашкой словами реестра;
- удаление: `devices.remove(…, notify=True)`; устройства уже нет — как удалённое; отказ — всплывашкой;
- пользователь: удаление удерживаемого и своего, блокировка своей причиной, «не ты блокировал» без
  действия, пауза и её снятие — действия агента; паузу администратора не снять — его слова.

Цена ошибки: бот и агент оба пишут стороне — два сообщения; действие мимо агента — без прав и
журнала; место, записанное до устройства, — после отмены ввода имени чужой профиль вырос, а устройства нет.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Parties
from awgbot.bot import texts, ui
from awgbot.bot.agent import AgentClient
from awgbot.bot.agent.refusal import tag
from awgbot.bot.callbacks import BlockCB, ClientCB, DelDeviceCB, PauseCB, ReassignCB
from awgbot.bot.handlers import client as client_h
from awgbot.bot.handlers.admin import devacts, devcards
from awgbot.bot.handlers.client.home import ADMIN_PAUSE_REFUSED
from awgbot.bot.inputs import DEVICE_NAME_MAX
from awgbot.bot.screens import admdevices as adm
from awgbot.bot.store import Store
from awgbot.proto.errors import ApiError
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import ADMIN, ADMIN_TG, DEVICE, PROFILE, USER, USER_TG
from tests.fakeagent_samples.devices import OWNER

pytestmark = pytest.mark.e2e

ADMIN_ACTOR, USER_ACTOR = f"telegram:{ADMIN_TG}", f"telegram:{USER_TG}"
OWN = 1                                  # профиль администратора (образец users.admin)
HOLDER = 21


def _acts(fake) -> list[tuple[str, str | None, dict]]:
    return [(d.op, d.actor, dict(d.args)) for d in fake.acts]


def _sent_to(chat: Chat, uid: int) -> list:
    return [c for c in chat.calls if c.head.startswith("+ send") and f"чат tg {uid}" in c.head]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _world(fake, tmp_path, uid, role, *routers):
    for router in routers:
        router._parent_router = None                 # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(fake), *routers, role=role, store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, uid)


# ── администратор ────────────────────────────────────────────────────────────

@pytest.fixture()
def admin_fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=ADMIN_ACTOR, participant=ADMIN, roles=["admin"], profile=OWN,
                                      holder=None, held=[], name="Admin"))
    phone = agent.samples["devices.get"]
    agent.answer("devices.add", lambda profile, name, notify=False, add_slot=False: replace(
        phone, id=DEVICE + 1, profile=profile, name=name))
    return agent


@pytest.fixture()
def admin(admin_fake, tmp_path):
    return _world(admin_fake, tmp_path, ADMIN_TG, "admin", devacts.router, devcards.router)


async def test_the_seat_is_not_written_before_the_name_and_goes_with_the_device_in_one_action(admin_fake, admin):
    admin_fake.answer("devices.count", 3)                          # профиль: 3 из 3
    await admin.press(ClientCB(action="add_device_slot", client_id=PROFILE))
    assert admin_fake.acts == [], "место записано до устройства — отмена ввода имени оставит его без устройства"
    owner = adm.owner_of(admin_fake.samples["users.get"])
    assert _bodies(admin)[-1] == texts.add_device_prompt_admin(owner, 3, 4), "приглашение — с местами после"
    assert not [s for s in admin_fake.calls if s.op == "users.recipients"]
    await admin.say("Планшет")
    assert _acts(admin_fake) == [("devices.add", ADMIN_ACTOR, {"profile": PROFILE, "name": "Планшет",
                                                               "notify": True, "add_slot": True})]
    assert not _sent_to(admin, USER_TG), "бот пишет владельцу сам"


async def test_a_free_seat_asks_the_name_without_an_action_or_a_word(admin_fake, admin):
    await admin.press(ClientCB(action="add_device_slot", client_id=PROFILE))     # образец: 1 из 3
    assert admin_fake.acts == [] and not _sent_to(admin, USER_TG)
    owner = adm.owner_of(admin_fake.samples["users.get"])
    assert _bodies(admin)[-1] == texts.add_device_prompt_admin(owner, 1, 3)


async def test_the_admins_own_profile_gets_the_seat_without_a_word(admin_fake, admin):
    admin_fake.answer("devices.count", 5)
    admin_fake.answer("users.get", admin_fake.samples["users.admin"])           # профиль администратора, 5 из 5
    await admin.press(ClientCB(action="add_device_slot", client_id=OWN))
    assert not [s for s in admin_fake.calls if s.op == "users.recipients"]
    await admin.say("Планшет")
    assert [a[0] for a in _acts(admin_fake)] == ["devices.add"]
    assert not [c for c in admin.calls if c.head.startswith("+ send") and "чат tg" in c.head]


async def test_a_new_device_is_an_agent_action_that_tells_the_owner(admin_fake, admin):
    await admin.press(ClientCB(action="add_device_slot", client_id=PROFILE))
    await admin.say("Планшет")
    assert _acts(admin_fake) == [("devices.add", ADMIN_ACTOR, {"profile": PROFILE, "name": "Планшет",
                                                               "notify": True, "add_slot": True})]
    assert not _sent_to(admin, USER_TG), "бот пишет владельцу сам"


async def test_the_plain_add_button_asks_for_no_seat(admin_fake, admin):
    """«➕ Устройство» при свободном месте — то же действие, что и прежде, без места; отметка «с местом»
    от брошенного диалога «➕ Слот и добавить» на него не переходит."""
    await admin.press(ClientCB(action="add_device_slot", client_id=PROFILE))     # диалог начат и брошен
    await admin.press(ClientCB(action="add_device", client_id=PROFILE))          # образец: 1 из 3
    await admin.say("Планшет")
    assert _acts(admin_fake) == [("devices.add", ADMIN_ACTOR, {"profile": PROFILE, "name": "Планшет",
                                                               "notify": True})]


async def test_a_name_longer_than_the_contract_is_asked_again_without_an_action(admin_fake, admin):
    await admin.press(ClientCB(action="add_device_slot", client_id=PROFILE))
    await admin.say("x" * (DEVICE_NAME_MAX + 1))
    assert admin_fake.acts == []
    assert texts.name_too_long(DEVICE_NAME_MAX) in _bodies(admin)[-1]


async def test_no_seat_left_while_typing_is_the_race_line(admin_fake, admin, monkeypatch):
    from awgbot.bot.screens import bridge
    notes: list[str] = []

    async def back(message, store, data, role, note="", state=None):
        notes.append(note)                           # экран-контекст (карточку профиля) строит прежний слой
    monkeypatch.setattr(bridge, "back_to_context", back)
    admin_fake.refuse("devices.add", "failed", {"why": "no_seat"})
    await admin.press(ClientCB(action="add_device_slot", client_id=PROFILE))
    await admin.say("Планшет")
    assert notes == [texts.LIMIT_REACHED_RACE]
    assert not _sent_to(admin, USER_TG)


async def test_a_move_with_a_free_seat_asks_the_agent_to_tell_the_sides(admin_fake, admin):
    await admin.press(ReassignCB(device_id=DEVICE, client_id=PROFILE, stage="go"))
    assert _acts(admin_fake) == [("devices.move", ADMIN_ACTOR, {"device": DEVICE, "profile": PROFILE,
                                                                "add_slot": False, "notify": True})]
    assert "Перенесено" in _toasts(admin)
    assert not [c for c in admin.calls if c.head.startswith("+ send")], "бот пишет сторонам сам"


async def test_a_move_without_a_seat_is_a_question_without_an_action(admin_fake, admin):
    admin_fake.answer("devices.count", 3)
    await admin.press(ReassignCB(device_id=DEVICE, client_id=PROFILE, stage="go"))
    assert admin_fake.acts == []
    await admin.press(ReassignCB(device_id=DEVICE, client_id=PROFILE, stage="slot_yes"))
    assert [(op, args["add_slot"], args["notify"]) for op, _a, args in _acts(admin_fake)] == [
        ("devices.move", True, True)]


async def test_a_refused_move_is_a_toast_in_the_words_of_the_registry(admin_fake, admin):
    admin_fake.refuse("devices.move", "failed", {"why": "no_key"})
    await admin.press(ReassignCB(device_id=DEVICE, client_id=PROFILE, stage="slot_yes"))
    assert _toasts(admin) == [ui.toast(tag(ApiError("failed", {"why": "no_key"}), "devices.move"))]


async def test_the_admin_removal_asks_the_agent_to_tell_the_holder(admin_fake, admin):
    await admin.press(DelDeviceCB(device_id=DEVICE, stage="confirm"))
    assert _acts(admin_fake) == [("devices.remove", ADMIN_ACTOR, {"device": DEVICE, "notify": True})]
    assert _bodies(admin)[-1].startswith(texts.device_deleted_note(admin_fake.samples["devices.get"]))


async def test_a_device_already_gone_is_removed_as_before_and_a_refusal_is_a_toast(admin_fake, admin):
    admin_fake.refuse("devices.remove", "failed", {"why": "no_device"})
    await admin.press(DelDeviceCB(device_id=DEVICE, stage="confirm"))
    assert _toasts(admin) == [] and _bodies(admin)
    admin_fake.refuse("devices.remove", "failed", {"why": "core", "via": "DUMMY"})
    await admin.press(DelDeviceCB(device_id=DEVICE, stage="confirm"))
    assert _toasts(admin) == [ui.toast(tag(ApiError("failed", {"why": "core", "via": "DUMMY"}), "devices.remove"))]


# ── пользователь ─────────────────────────────────────────────────────────────

@pytest.fixture()
def user_fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=USER_ACTOR, participant=USER, roles=["user"], profile=PROFILE,
                                      holder=PROFILE, held=[DEVICE + 2], name="Vera"))
    return agent


@pytest.fixture()
def user(user_fake, tmp_path):
    return _world(user_fake, tmp_path, USER_TG, "client", client_h.router)


async def test_the_holder_removing_a_held_device_asks_the_agent_and_lands_on_the_devices(user_fake, user):
    held = replace(user_fake.samples["devices.get"], id=DEVICE + 2, profile=9, holder=PROFILE, name="Чужое")
    user_fake.answer("devices.get", held)
    user_fake.answer("devices.parties", Parties(device=DEVICE + 2, owner=replace(OWNER, profile=9, name="Петя"),
                                                holder=OWNER))
    await user.press(DelDeviceCB(device_id=DEVICE + 2, stage="confirm"))
    assert _acts(user_fake) == [("devices.remove", USER_ACTOR, {"device": DEVICE + 2, "notify": True})]
    assert _bodies(user)[-1].startswith(texts.device_removed("Чужое"))


async def test_removing_the_own_device_says_the_free_seats(user_fake, user):
    await user.press(DelDeviceCB(device_id=DEVICE, stage="confirm"))
    assert _acts(user_fake) == [("devices.remove", USER_ACTOR, {"device": DEVICE, "notify": True})]
    assert _bodies(user)[-1].startswith(texts.device_deleted("Phone", 1, 3))


async def test_the_own_block_is_the_user_reason_and_unblocking_another_reason_is_refused(user_fake, user):
    await user.press(BlockCB(target="dev", action="block", ref=DEVICE, kind="user"))
    assert _acts(user_fake) == [("blocks.device_block", USER_ACTOR, {"device": DEVICE, "reason": "user",
                                                                     "notify": True})]
    user_fake.answer("devices.get", replace(user_fake.samples["devices.get"], blocked=["admin_notified"]))
    await user.press(BlockCB(target="dev", action="menu_unblock", ref=DEVICE))
    assert len(user_fake.acts) == 1, "снята чужая причина"
    user_fake.answer("devices.get", replace(user_fake.samples["devices.get"], blocked=["user"]))
    await user.press(BlockCB(target="dev", action="menu_unblock", ref=DEVICE))
    assert _acts(user_fake)[-1] == ("blocks.device_unblock", USER_ACTOR, {"device": DEVICE, "reason": "user",
                                                                          "notify": True})


async def test_a_lent_device_is_not_blocked_by_its_owner(user_fake, user):
    user_fake.answer("devices.get", replace(user_fake.samples["devices.get"], holder=HOLDER))
    await user.press(BlockCB(target="dev", action="block", ref=DEVICE, kind="user"))
    assert user_fake.acts == [] and _toasts(user) == [ui.Toast.no_device]


async def test_the_pause_and_its_lifting_are_agent_actions(user_fake, user, monkeypatch):
    from awgbot.bot.handlers.client import pause as pause_h

    async def no_screen(*_a):
        return None                                  # экран подписки после паузы — не предмет этого теста
    monkeypatch.setattr(pause_h.hs, "sub_screen", no_screen)
    await user.press(PauseCB(action="pick", ref=PROFILE, days=7))
    assert _acts(user_fake) == [("subscription.pause", USER_ACTOR, {"profile": PROFILE, "days": 7})]
    user_fake.refuse("subscription.pause", "failed", {"why": "no_pause"})
    await user.press(PauseCB(action="pick", ref=PROFILE, days=5))        # другое нажатие — другой ключ
    assert texts.pause_unavailable() in _toasts(user)


async def test_lifting_an_admin_pause_set_meanwhile_is_his_words(user_fake, user, monkeypatch):
    from awgbot.bot.handlers.client import pause as pause_h

    async def own_pause(*_a):
        return True
    monkeypatch.setattr(pause_h, "user_pause_guard", own_pause)
    user_fake.refuse("subscription.resume", "denied", {"why": "admin_pause"})
    await user.press(PauseCB(action="resume", ref=PROFILE))
    assert _acts(user_fake) == [("subscription.resume", USER_ACTOR, {"profile": PROFILE, "by": "owner"})]
    assert _toasts(user) == [ADMIN_PAUSE_REFUSED]
    user_fake.refuse("subscription.resume", "failed", {"why": "not_paused"})
    await user.press(PauseCB(action="resume", ref=PROFILE))
    assert _toasts(user)[-1] == ui.Toast.not_paused
