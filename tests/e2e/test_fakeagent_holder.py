"""Гость-держатель на подставном агенте: экраны и действия — без базы агента и службы хоста.

- главная: «кто я» свежим ответом (кэш охраны входа мог устареть), живость сервера и РФ-доступ
  профиля-держателя — одной пачкой; удерживаемые устройства, подписка владельца (`devices.donor`) и
  его предел трафика — второй; текст — тот же, что прежний, из вида владельца с прежними именами полей;
- «📱 Устройства» и карточка — удерживаемые по свежему «кто я»; устройство, которое гость не держит
  (агент отказал), — «устройства нет»;
- выдача — чтение конфига у агента; отказ выдачи — строкой под главной;
- блокировка своей кнопкой и удаление — действия агента от нажавшего (`notify` — сторонам говорит агент,
  бот не пишет владельцу сам).

Цена ошибки: экран гостя, снова собранный прежним слоем, держит его живым там, где его уже не ищут;
гость, увидевший устройство, которое у него уже забрали, выдаёт себе чужой конфиг.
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
from awgbot.bot.callbacks import BlockCB, DelDeviceCB, FriendCB
from awgbot.bot.handlers import friend
from awgbot.bot.store import Store
from awgbot.proto.errors import ApiError
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import DEVICE, USER_TG
from tests.fakeagent_samples.devices import OWNER

pytestmark = pytest.mark.e2e

GUEST_TG, GUEST, HOLDER = 6262, 9, 31
ACTOR = f"telegram:{GUEST_TG}"
GUEST_PARTY = Party(profile=HOLDER, name="Артём",
                    bindings=[BindingRef(provider="telegram", subject=str(GUEST_TG), label="Артём Т", handle="")])


def _ops(fake) -> list[str]:
    return [c.op for c in fake.calls]


def _acts(fake) -> list[tuple[str, str | None, dict]]:
    return [(d.op, d.actor, dict(d.args)) for d in fake.acts]


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=ACTOR, participant=GUEST, roles=["holder"], profile=None, holder=HOLDER,
                                      held=[DEVICE], name="Артём"))
    agent.answer("devices.get", replace(agent.samples["devices.get"], holder=HOLDER))
    agent.answer("devices.parties", Parties(device=DEVICE, owner=OWNER, holder=GUEST_PARTY))
    return agent


@pytest.fixture()
def chat(fake, tmp_path):
    friend.router._parent_router = None              # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(fake), friend.router, role="invited", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, GUEST_TG, name="Артём")


async def test_the_main_screen_reads_the_agent_in_two_batches_and_says_the_old_words(fake, chat):
    await chat.say("/start")
    ops = _ops(fake)
    assert ops.count("access.whoami") >= 2, "главная не перечитала «кто я»"   # охрана и свежий ответ экрана
    for op in ("health.server_ok", "routing.shown", "devices.get", "traffic.of_device", "devices.parties",
               "devices.donor", "traffic.owner_limit"):
        assert op in ops, op
    assert [c.args for c in fake.calls if c.op == "routing.shown"] == [{"profile": HOLDER}]
    assert [c.args for c in fake.calls if c.op == "devices.donor"] == [{"device": DEVICE}]
    body = _bodies(chat)[-1]
    # имя — подпись аккаунта гостя у стороны устройства; владелец — ссылкой на его аккаунт
    assert body.startswith("👋 <b>Артём Т</b>")
    assert f'💳 Подписка профиля <a href="tg://user?id={USER_TG}">Vera</a>: 🟢 активна' in body


async def test_a_donor_with_an_expired_subscription_is_the_old_access_line(fake, chat):
    fake.answer("devices.donor", replace(fake.samples["devices.donor"], status="expired"))
    await chat.say("/start")
    assert f'🔴 У профиля <a href="tg://user?id={USER_TG}">Vera</a> истекла подписка' in _bodies(chat)[-1]


async def test_a_silent_admin_pause_of_the_donor_stays_hidden(fake, chat):
    fake.answer("devices.donor", replace(fake.samples["devices.donor"], blocked=["paused", "admin_silent"],
                                         pause="admin_open"))
    await chat.say("/start")
    body = _bodies(chat)[-1]
    assert "на паузе" not in body and "🟢 активна" in body


async def test_without_held_devices_the_name_is_the_account_and_no_donor_is_read(fake, chat):
    fake.answer("access.whoami", replace(fake.samples["access.whoami"], actor=ACTOR, roles=["holder"],
                                         profile=None, holder=HOLDER, held=[], name="Профиль"))
    await chat.say("/start")
    assert "devices.donor" not in _ops(fake)
    assert _bodies(chat)[-1].startswith("👋 <b>Артём</b> · устройств нет")


def _labels(chat: Chat) -> list[str]:
    last = [c for c in chat.calls if c.head.startswith(("+ send", "= edit")) and c.markup is not None][-1]
    return [b.text for row in last.markup.inline_keyboard for b in row]


async def test_the_list_and_the_card_show_only_what_the_guest_holds(fake, chat):
    await chat.press(FriendCB(action="list").pack())
    assert any("Phone" in label for label in _labels(chat))
    fake.refuse("devices.get", "denied", {"why": "owner"})
    await chat.press(FriendCB(action="open", device_id=DEVICE).pack())
    assert [c.toast for c in chat.calls if c.toast] == [ui.Toast.no_device]


async def test_a_device_gone_between_the_batches_is_not_on_the_list(fake, chat):
    fake.answer("access.whoami", replace(fake.samples["access.whoami"], actor=ACTOR, roles=["holder"],
                                         profile=None, holder=HOLDER, held=[DEVICE, DEVICE + 5], name="Артём"))
    held = fake.samples["devices.get"]

    def get(device):
        if device == DEVICE + 5:
            raise ApiError("failed", {"why": "no_device"})
        return held
    fake.answer("devices.get", get)
    await chat.press(FriendCB(action="list").pack())
    assert [c.args for c in fake.calls if c.op == "devices.get"] == [{"device": DEVICE}, {"device": DEVICE + 5}]
    assert _bodies(chat)[-1].startswith("📱 <b>Устройства</b> · 1 ")
    assert [label for label in _labels(chat) if "Phone" in label] and len(_labels(chat)) == 2   # и «В меню»


async def test_issuing_reads_the_config_from_the_agent_and_a_refusal_is_a_line_under_the_main(fake, chat):
    await chat.press(FriendCB(action="gen_link", device_id=DEVICE).pack())
    assert [c.args for c in fake.calls if c.op == "configs.of_device"] == [{"device": DEVICE}]
    fake.refuse("configs.of_device", "failed", {"why": "no_device"})
    await chat.press(FriendCB(action="gen_link", device_id=DEVICE).pack())
    bodies = _bodies(chat)
    assert bodies[-2] == texts.issue_failed(tag(ApiError("failed", {"why": "no_device"}), "configs.of_device"))
    assert bodies[-1].startswith("👋 <b>Артём Т</b>")


async def test_block_and_delete_are_agent_actions_from_the_presser(fake, chat):
    await chat.press(BlockCB(target="dev", action="block", ref=DEVICE, kind="user").pack())
    await chat.press(DelDeviceCB(device_id=DEVICE, stage="confirm").pack())
    assert _acts(fake) == [("blocks.device_block", ACTOR, {"device": DEVICE, "reason": "user", "notify": True}),
                           ("devices.remove", ACTOR, {"device": DEVICE, "notify": True})]
    assert not [c for c in chat.calls if c.head.startswith("+ send") and f"чат tg {USER_TG}" in c.head], \
        "бот пишет владельцу сам"
