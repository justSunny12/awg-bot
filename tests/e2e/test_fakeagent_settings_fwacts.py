"""Действия «🛡 SSH-доступ» на подставном агенте: роутер настроек, макет Bot API — без базы агента и
службы хоста.

- кнопка фильтра — действие модуля фильтра от нажавшего под ключом события, один раз; раздел после
  него — одной пачкой (фильтр, порт sshd, владелец конфига);
- «➖ адрес» читает раздел одной пачкой, сверяет номер с меткой и убирает ровно показанный адрес; тем
  же чтением рисует раздел при сдвинувшемся списке;
- «✅ Подтвердить» читает идущую проверку и последний итог одной пачкой и подтверждает проверку с
  номером кнопки; кнопка не идущей проверки до действия не доходит;
- кнопка без номера проверки к агенту не ходит вовсе.

Цена ошибки: действие мимо агента — без прав и журнала; два обхода там, где экран — одна пачка, —
раздел с состоянием из разных моментов; подтверждение «идущей, какая есть» — чужая проверка принята.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.access.model import Who
from awgbot.bot import keyboards as kb
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settings as settings_h
from awgbot.bot.store import Store
from tests.botkit import Chat, dispatcher
from tests.e2e.test_fakeagent_settings_sshport import Counting
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples.firewall import END, NET, TRIAL

pytestmark = pytest.mark.e2e

UID = 4344
ACTOR = f"telegram:{UID}"
SECTION = ("firewall.state", "sshaccess.port", "sshaccess.owner")


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=ACTOR, participant=1, roles=["admin"], profile=None, holder=None,
                                      held=[], name="Admin"))
    owner = agent.samples["sshaccess.owner"]
    agent.answer("sshaccess.owner", replace(owner, kind="", detail="", files=[]))
    return agent


@pytest.fixture()
def world(fake, tmp_path):
    counting = Counting(fake)
    router = settings_h.router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(counting), router, role="admin", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, UID), counting


def _acts(fake: FakeAgent) -> list[tuple[str, str | None]]:
    return [(a.op, a.actor) for a in fake.acts]


@pytest.mark.parametrize("key, op", [("on", "firewall.enable"), ("off", "firewall.disable")])
async def test_a_filter_button_acts_once_and_the_section_is_one_batch(world, fake, key, op):
    chat, counting = world
    await chat.press(SetCB(sec="fw", act="do", key=key).pack())
    assert _acts(fake) == [(op, ACTOR)]
    assert fake.acts[0].idem                                   # действие — под ключом события
    assert counting.trips == [op, SECTION]


async def test_remove_reads_the_section_once_and_removes_the_shown_address(world, fake):
    chat, counting = world
    await chat.press(SetCB(sec="fw", act="do", key="del", val=f"0.{kb.entry_tag(NET)}").pack())
    assert _acts(fake) == [("firewall.allow_remove", ACTOR)]
    assert fake.acts[0].args == {"entries": [NET]}
    assert counting.trips == [SECTION, "firewall.allow_remove", SECTION]


async def test_a_shifted_list_is_redrawn_from_the_same_read(world, fake):
    chat, counting = world
    await chat.press(SetCB(sec="fw", act="do", key="del", val="0.deadbeef").pack())
    assert not fake.acts and counting.trips == [SECTION]


async def test_confirm_reads_the_check_in_one_batch_and_confirms_its_number(world, fake):
    chat, counting = world
    fake.answer("firewall.trial", TRIAL)
    await chat.press(SetCB(sec="fw", act="do", key="confirm", val=str(TRIAL.id)).pack())
    assert counting.trips == [("firewall.trial", "firewall.last"), "firewall.confirm"]
    assert _acts(fake) == [("firewall.confirm", ACTOR)] and fake.acts[0].args == {"trial": TRIAL.id}


async def test_a_button_of_another_check_does_not_confirm(world, fake):
    chat, counting = world
    fake.answer("firewall.trial", TRIAL)
    fake.answer("firewall.last", END)
    await chat.press(SetCB(sec="fw", act="do", key="confirm", val=str(TRIAL.id + 1)).pack())
    assert not fake.acts and counting.trips == [("firewall.trial", "firewall.last")]


@pytest.mark.parametrize("key", ["confirm", "rollback"])
async def test_a_button_without_a_number_does_not_reach_the_agent(world, fake, key):
    chat, counting = world
    await chat.press(SetCB(sec="fw", act="do", key=key).pack())
    assert counting.trips == [] and not fake.acts
