"""Вход по коду на подставном агенте: приглашение профиля и код передачи устройства — одно действие
`identity.claim` от `telegram:<номер>` под ключом события; обработчики роутера пользователя, макет Bot
API, хранилище бота во временном каталоге — без базы агента и службы хоста.

- незнакомец с приглашением: «кто я», затем предъявление, «доступ открыт» с выбором устройства,
  администратору — уведомление с профилем из ответа агента;
- незнакомец с кодом передачи: подпись предъявления — имя из Telegram; «тебе передали» с именем
  устройства из агента; владельцу — уведомление по его привязке;
- проверки до предъявления: уже пользователь — «уже есть доступ», администратор с кодом передачи —
  «принимать незачем», код не того вида — «такого кода нет»; агент при этом не действует;
- отказы агента — прежними словами; правило одного дарителя называет то, что человек держит, и
  дарителя — по сторонам первого удерживаемого;
- держатель по приглашению: что переедет и от кого — читается до предъявления; после — «перенесено» и
  главная пользователя над агентом;
- предъявивший код меняет роль: запись охраны входа о нём забывается до ответа, и следующее его
  событие видит новую роль без ожидания срока записи.

Цена ошибки: код, предъявленный мимо агента или не от того аккаунта, — без прав и журнала; действие
на «уже есть доступ» — второй профиль; человек, которому открыли доступ, ещё четверть минуты слышит
«не узнаю тебя».
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Parties, Party
from awgbot.agent.enums import ActivationStatus
from awgbot.agent.identity.model import BindingRef, Claimed
from awgbot.bot import middleware, texts
from awgbot.bot.agent import Scope
from awgbot.bot.handlers import client as client_h
from awgbot.bot.handlers import friend as friend_h
from awgbot.bot.middleware import AccessMiddleware
from awgbot.bot.screens.bridge import Bridge
from awgbot.bot.store import Store
from awgbot.common import config
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import DEVICE, PROFILE, USER, USER_TG

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{USER_TG}"
INVITE, HANDOVER = "CDUMMYCODE01", "FDUMMYCODE01"
DONOR, OTHER = 9, 10
STRANGER = Who(actor=ACTOR, participant=None, roles=[], profile=None, holder=None, held=[], name="")
USER_WHO = Who(actor=ACTOR, participant=USER, roles=["user"], profile=PROFILE, holder=None, held=[], name="Vera")


def _party(profile: int, name: str, tg: int) -> Party:
    return Party(profile=profile, name=name, bindings=[BindingRef(provider="telegram", subject=str(tg), label=name,
                                                                  handle="")])


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", STRANGER)
    agent.answer("identity.claim", Claimed(purpose="profile", participant=USER, fresh=True, target=PROFILE,
                                           dropped=[]))
    agent.answer("devices.parties", Parties(device=DEVICE, owner=_party(DONOR, "Donor", 7001), holder=None))
    return agent


def _services() -> SimpleNamespace:
    """Что обработчикам ещё нужно от прежнего слоя: форма кода администратора, имя бота, РФ-доступ на главной
    (его модуля на проводе нет) и места дарителя для уведомления — без базы."""
    return SimpleNamespace(admin_code_shaped=lambda _t: False, bot_username="", device_quota=lambda pid: (0, 3),
                           routing_client_visible=lambda p: False, routing_health_for_client=lambda p: None,
                           routing_profile_on=lambda pid: False)


def _world(fake, tmp_path, role: str):
    routers = [client_h.router] if role != "invited" else [friend_h.router]
    for router in routers:
        router._parent_router = None                 # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(fake.client(), *routers, role=role, store=Store(str(tmp_path / "ui.db")))
    dp["services"] = _services()
    return Chat(dp, USER_TG, name="Artem")


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith("+ send") and "→" not in c.head]


def _told(chat: Chat, tg: int) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith("+ send") and c.head.endswith(f"tg {tg}")]


def _acts(fake: FakeAgent) -> list[tuple]:
    return [(d.op, d.actor, d.idem, d.args) for d in fake.acts]


# ── незнакомец ───────────────────────────────────────────────────────────────

async def test_an_invite_from_a_stranger_is_one_claim_of_his_account_under_the_event_key(fake, tmp_path):
    chat = _world(fake, tmp_path, "activation")
    number = await chat.say(f"/start {INVITE}")
    assert _acts(fake) == [("identity.claim", ACTOR, f"u{number}.1", {"code": INVITE})]     # без подписи
    ops = [s.op for s in fake.calls]
    assert ops.index("access.whoami") < ops.index("identity.claim") < ops.index("users.get")
    assert _sent(chat)[-1] == texts.ACTIVATION_OK_HELP
    assert any("доступ активирован" in t for t in _told(chat, config.ADMIN_ID)), "администратор не узнал"


async def test_a_handover_code_from_a_stranger_names_the_holder_and_tells_the_owner(fake, tmp_path):
    fake.answer("identity.claim", Claimed(purpose="holder", participant=USER, fresh=True, target=DEVICE, dropped=[]))
    chat = _world(fake, tmp_path, "activation")
    number = await chat.say(f"/code {HANDOVER}")
    assert _acts(fake) == [("identity.claim", ACTOR, f"u{number}.1", {"code": HANDOVER, "label": "Artem"})]
    assert _sent(chat)[-1] == texts.friend_activated("Phone")
    assert any("принял приглашение" in t for t in _told(chat, 7001)), "владелец не узнал"


@pytest.mark.parametrize("who, code, words", [
    (USER_WHO, INVITE, texts.ACTIVATION_ALREADY),
    (replace(STRANGER, roles=["admin"]), HANDOVER, texts.FRIEND_ALREADY_USER),
    (STRANGER, "CDUMMY", texts.ACTIVATION_INVALID),
    (STRANGER, "Fdev-7", texts.ACTIVATION_INVALID),
])
async def test_what_is_refused_before_the_claim_never_reaches_the_agent(fake, tmp_path, who, code, words):
    fake.answer("access.whoami", who)
    chat = _world(fake, tmp_path, "activation")
    await chat.say(f"/code {code}")
    assert fake.acts == [] and _sent(chat)[-1] == words


@pytest.mark.parametrize("code, why, words", [
    (INVITE, "code_unknown", texts.ACTIVATION_INVALID),
    (INVITE, "code_expired", texts.ACTIVATION_INVALID),
    (INVITE, "has_access", texts.ACTIVATION_ALREADY),
    (HANDOVER, "admin", texts.FRIEND_ALREADY_USER),
    (HANDOVER, "own_device", texts.ACTIVATION_INVALID),           # незнакомцу — как любой иной отказ кода
])
async def test_a_refused_claim_from_a_stranger_speaks_the_old_words(fake, tmp_path, code, why, words):
    fake.refuse("identity.claim", "failed", {"why": why})
    chat = _world(fake, tmp_path, "activation")
    await chat.say(f"/start {code}")
    assert [(d.op, d.outcome) for d in fake.acts] == [("identity.claim", "failed")]
    assert _sent(chat)[-1] == words and _told(chat, config.ADMIN_ID) == []


# ── у кого уже есть профиль ─────────────────────────────────────────────────

async def test_a_second_handover_code_of_another_owner_names_what_is_held_and_from_whom(fake, tmp_path):
    held = replace(fake.samples["devices.get"], id=13, name="Held", profile=DONOR, holder=PROFILE)
    fake.answer("access.whoami", replace(USER_WHO, holder=PROFILE, held=[13]))
    fake.answer("devices.get", held)
    fake.refuse("identity.claim", "failed", {"why": "other_donor", "profile": DONOR})
    chat = _world(fake, tmp_path, "client")
    await chat.say(f"/code {HANDOVER}")
    words = _sent(chat)[-1]
    assert "«Held»" in words and "Donor" in words and words.startswith("⛔"), words


async def test_an_own_device_code_is_the_own_device_words_for_a_member(fake, tmp_path):
    fake.answer("access.whoami", USER_WHO)
    fake.refuse("identity.claim", "failed", {"why": "own_device"})
    chat = _world(fake, tmp_path, "client")
    await chat.say(f"/code {HANDOVER}")
    assert _sent(chat)[-1] == texts.OWN_DEVICE_CODE


async def test_an_invite_to_a_user_is_already_and_his_main_screen_without_a_claim(fake, tmp_path):
    fake.answer("access.whoami", USER_WHO)
    chat = _world(fake, tmp_path, "client")
    await chat.say(f"/code {INVITE}")
    assert fake.acts == [] and texts.ACTIVATION_ALREADY in _sent(chat)
    assert "Vera" in _sent(chat)[-1], "главная пользователя не показана"


async def test_a_holder_taking_an_invite_reads_what_moves_first_and_lands_on_the_users_main(fake, tmp_path):
    state = {"claimed": False}
    held = replace(fake.samples["devices.get"], id=13, name="Held", profile=DONOR, holder=8)
    guest = Who(actor=ACTOR, participant=USER, roles=["holder"], profile=None, holder=8, held=[13], name="Artem")

    def claim(code, label):
        state["claimed"] = True
        return Claimed(purpose="profile", participant=USER, fresh=False, target=PROFILE, dropped=[])
    fake.answer("access.whoami", lambda: USER_WHO if state["claimed"] else guest)
    fake.answer("devices.get", held)
    fake.answer("identity.claim", claim)
    chat = _world(fake, tmp_path, "invited")
    await chat.say(f"/code {INVITE}")
    ops = [s.op for s in fake.calls]
    first_claim = ops.index("identity.claim")
    assert "devices.get" in ops[:first_claim] and "devices.parties" in ops[:first_claim], "что переедет — не до кода"
    shown = _sent(chat)
    assert any(t.startswith(texts.ACTIVATION_OK) and "• Held" in t for t in shown), shown
    assert "Vera" in shown[-1], "главная нового пользователя не показана"


# ── роль меняется сразу ─────────────────────────────────────────────────────

def _guarded(fake, tmp_path):
    """Диспетчер с настоящей охраной входа над подставным агентом: профиль прежнего вида — заглушка."""
    profile = SimpleNamespace(id=PROFILE, tg_id=USER_TG, is_service=False, is_guest=False, name="Vera",
                              activation_status=ActivationStatus.ACTIVE, tg_name="Artem", tg_username="")
    agent = fake.client()
    dp = Dispatcher(storage=MemoryStorage())
    dp["agent"], dp["store"] = agent, Store(str(tmp_path / "ui.db"))
    dp["services"] = _services()
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(Scope())
        observer.outer_middleware(AccessMiddleware(agent, client_of=lambda pid: profile if pid == PROFILE else None))
        observer.outer_middleware(Bridge())
    router = client_h.router
    router._parent_router = None
    dp.include_router(router)
    return Chat(dp, USER_TG, name="Artem")


@pytest.fixture()
def turning(fake):
    """Агент, у которого предъявленное приглашение делает незнакомца пользователем."""
    state = {"claimed": False}

    def claim(code, label):
        state["claimed"] = True
        return Claimed(purpose="profile", participant=USER, fresh=True, target=PROFILE, dropped=[])
    fake.answer("access.whoami", lambda: USER_WHO if state["claimed"] else STRANGER)
    fake.answer("identity.claim", claim)
    return fake


async def test_the_next_event_after_a_claim_sees_the_new_role_at_once(turning, tmp_path):
    from awgbot.agent import access_cache
    access_cache.invalidate_all()
    chat = _guarded(turning, tmp_path)
    await chat.say("/start")
    assert _sent(chat)[-1] == texts.COLD_START_GREETING
    await chat.say(f"/start {INVITE}")
    await chat.say("/start")
    assert "Vera" in _sent(chat)[-1], "после кода роль осталась прежней до срока записи охраны"


async def test_without_forgetting_the_old_role_would_stay(turning, tmp_path, monkeypatch):
    """Обратная проверка: если запись охраны не забыть, следующее событие ещё в прежней роли — тест выше
    ловит именно забывание, а не сброс по записи в базу."""
    from awgbot.agent import access_cache
    access_cache.invalidate_all()
    monkeypatch.setattr(middleware, "forget", lambda uid: None)
    chat = _guarded(turning, tmp_path)
    await chat.say("/start")
    await chat.say(f"/start {INVITE}")
    await chat.say("/start")
    assert _sent(chat)[-1] == texts.COLD_START_GREETING
