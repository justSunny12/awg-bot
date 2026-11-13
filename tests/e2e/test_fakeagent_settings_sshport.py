"""«🅿️ Порт» раздела «🛡 SSH-доступ» на подставном агенте: роутер настроек, макет Bot API, хранилище
бота во временном каталоге — без базы агента и службы хоста.

- приглашение и приём номера читают раздел одной пачкой (фильтр, порт sshd, владелец конфига);
  владелец, которого служба хоста не назвала, — «владельца не видно»: приглашение открывается;
- номер вне 1–65535 — переспрос без обращения к агенту; тот же порт — финишер без проверки
  занятости и смены; занятый — финишер без смены;
- свободный порт — действие агента `sshaccess.port_change` от нажавшего под ключом события, один
  раз; отказ sshd — словами реестра отказов первой строкой раздела; чужой владелец, появившийся
  к смене, — экран отказа;
- чужой владелец при нажатии «🅿️ Порт» — отказ экраном, ввод не открывается.

Цена ошибки: экран, собранный не одной пачкой, показывает порт, которого уже нет; смена мимо агента
— без прав и журнала; «не узнать владельца», принятое за отказ, — порт нельзя сменить вовсе.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.sshaccess.model import FOREIGN_OWNER, SSHD
from awgbot.bot import texts
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settings as settings_h
from awgbot.bot.roles import MAIN
from awgbot.bot.store import Store
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent

pytestmark = pytest.mark.e2e

UID = 4343
ACTOR = f"telegram:{UID}"
SECTION = ("firewall.state", "sshaccess.port", "sshaccess.owner")
PORT_BTN = SetCB(sec="fw", act="edit", key="port").pack()


class Counting:
    """Транспорт клиента, который считает обходы агента: вызов и пачка — по одному."""

    def __init__(self, inner: FakeAgent) -> None:
        self.inner, self.trips = inner, []

    @property
    def via(self) -> str:
        return self.inner.via

    def call(self, method, params=None, **kw):
        if method != "access.whoami":                # «кто я» на входе каждого события — не экран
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


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _acts(fake: FakeAgent) -> list[tuple[str, str | None]]:
    return [(a.op, a.actor) for a in fake.acts]


async def test_the_prompt_reads_the_section_in_one_batch(world):
    chat, counting = world
    await chat.press(PORT_BTN)
    assert counting.trips == [SECTION]
    assert _bodies(chat)[-1] == texts.ssh_port_ask(2222, MAIN)


async def test_an_unknown_owner_still_opens_the_prompt(world, fake):
    chat, _counting = world
    fake.refuse("sshaccess.owner", "unavailable", {"via": "core", "detail": "DUMMY"})
    await chat.press(PORT_BTN)
    assert _bodies(chat)[-1] == texts.ssh_port_ask(2222, MAIN)


async def test_a_foreign_owner_refuses_at_the_button(world, fake):
    chat, _counting = world
    owner = fake.samples["sshaccess.owner"]
    fake.answer("sshaccess.owner", replace(owner, kind="generator", detail="managed by ansible",
                                           files=["/etc/ssh/sshd_config"]))
    await chat.press(PORT_BTN)
    await chat.say("2200")
    assert _bodies(chat)[0].startswith("⛔ <b>Порт SSH здесь не меняется:</b>")
    assert not fake.acts and "sshaccess.port_busy" not in [s.op for s in fake.calls]


@pytest.mark.parametrize("raw", ["70000", "0", "порт"])
async def test_a_bad_number_is_asked_again_without_the_agent(world, raw):
    chat, counting = world
    await chat.press(PORT_BTN)
    counting.trips.clear()
    await chat.say(raw)
    assert counting.trips == []
    assert _bodies(chat)[-1] == "⚠️ Порт — число от 1 до 65535, попробуй ещё раз"


async def test_the_same_port_is_a_finisher_without_busy_check_or_change(world, fake):
    chat, _counting = world
    await chat.press(PORT_BTN)
    await chat.say("2222")
    assert _bodies(chat)[-1] == texts.ssh_port_same(2222)
    assert "sshaccess.port_busy" not in [s.op for s in fake.calls] and not fake.acts


async def test_a_busy_port_is_a_finisher_without_change(world, fake):
    chat, _counting = world
    fake.answer("sshaccess.port_busy", "nginx")
    await chat.press(PORT_BTN)
    await chat.say("8080")
    assert _bodies(chat)[-1] == texts.ssh_port_busy(8080, "nginx")
    assert not fake.acts


async def test_a_free_port_is_changed_once_by_the_presser(world, fake):
    chat, counting = world
    fake.answer("sshaccess.port_change", 22)
    await chat.press(PORT_BTN)
    await chat.say("2200")
    assert _acts(fake) == [("sshaccess.port_change", ACTOR)]
    assert fake.acts[0].idem                                   # действие — под ключом события
    assert _bodies(chat)[-1].startswith(texts.ssh_port_changed(22, 2200))
    # раздел после смены — снова одной пачкой
    assert counting.trips[-1] == SECTION


async def test_a_sshd_refusal_is_the_first_line_of_the_section(world, fake):
    chat, _counting = world
    fake.refuse("sshaccess.port_change", "failed", {"why": SSHD, "detail": "sshd -t: Bad configuration option"})
    await chat.press(PORT_BTN)
    await chat.say("2200")
    assert _bodies(chat)[-1].startswith("⚠️ Порт не изменён: sshd -t: Bad configuration option\n\n")


async def test_a_foreign_owner_at_the_change_is_the_refusal_screen(world, fake):
    chat, _counting = world
    fake.refuse("sshaccess.port_change", "failed", {"why": FOREIGN_OWNER, "kind": "generator", "where": "",
                                                    "listening": 2222})
    await chat.press(PORT_BTN)
    await chat.say("2200")
    assert _bodies(chat)[-1].startswith("⛔ <b>Смена порта SSH не выполнена:</b>")
