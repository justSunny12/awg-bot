"""Вид «🛡 SSH-доступ» и «✉️ E-mail» сервера из ответов агента — прежние ключи и прежние значения.

- вид раздела фильтра — словарь с теми же ключами, что отдавал прежний слой; «sshd не запущен» —
  только когда порты прочитаны и пусты (не прочитаны — не «не запущен»); владельца не видно —
  пустой владелец; устройства администратора — и при выключенном фильтре;
- раздел фильтра — одна пачка из трёх чтений; отказ владельца раздел не роняет, отказ фильтра — да
  («не узнать» не становится «выключено»);
- раздел почты — одна пачка (ящик, итог проверки, адрес для кода, настройки клавиатуры), итог
  проверки — прежней формы; проверка без ящика — неудача, а не отказ;
- клиент агента события берётся только у сборки с модулем: у шлюза почты на проводе нет — прежний
  путь; вне события — тоже.

Цена ошибки: другой ключ или иное значение — раздел печатает не те байты; «не узнать», принятое
за «нет», — ложное «sshd не запущен» или «фильтр выключен»; шлюз, пошедший к модулю, которого у
него нет, — падение раздела.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.notify.mail.model import CheckMark
from awgbot.agent.sshaccess.model import PortFact
from awgbot.agent.settings.model import Value
from awgbot.bot.agent import AgentClient, scope
from awgbot.bot.screens import bridge
from awgbot.bot.screens import firewall as fws
from awgbot.bot.screens import mail as mails
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port
from tests.fakeagent import FakeAgent

pytestmark = pytest.mark.unit

# ключи прежнего вида раздела (`firewall_screen` прежнего слоя)
LEGACY_KEYS = {"enabled", "present", "trial", "ufw", "firewalld", "listening", "drift", "owner", "owner_where",
               "owner_port", "owner_detail", "owner_files", "sshd_down", "ssh_port", "allow", "raw_allow",
               "unresolved", "held", "admin_ips", "nat", "bot_username"}


class Counting:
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


def _state(fake: FakeAgent, **over):
    return replace(fake.samples["firewall.state"], **over)


def _port(listening, known=True, drift=False) -> PortFact:
    return PortFact(conf=Port(22), listening=listening, ports=[] if listening is None else [listening], drift=drift,
                    known=known)


async def _in_event(agent, fn):
    async def run(_event, _data):
        return await fn()
    return await bridge.Bridge()(run, None, {"agent": agent})


# ── вид раздела фильтра ─────────────────────────────────────────────────────

def test_the_view_has_the_keys_of_the_old_screen():
    fake = FakeAgent("client")
    owner = fake.samples["sshaccess.owner"]
    st = fws.compose(_state(fake), _port(22), owner, "test_bot")
    assert set(st) == LEGACY_KEYS
    assert (st["ssh_port"], st["raw_allow"], st["allow"], st["owner_where"], st["owner_port"], st["bot_username"]) == \
        (2222, ["203.0.113.0/24"], ["203.0.113.0/24"], "/etc/ssh/sshd_config", 2222, "test_bot")


@pytest.mark.parametrize("listening, known, down", [(None, True, True), (None, False, False), (22, True, False)])
def test_a_stopped_sshd_is_only_read_ports_that_are_empty(listening, known, down):
    fake = FakeAgent("client")
    st = fws.compose(_state(fake), _port(listening, known), None)
    assert (st["sshd_down"], st["listening"]) == (down, listening)


def test_an_unseen_owner_is_an_empty_owner():
    fake = FakeAgent("client")
    st = fws.compose(_state(fake), _port(22), None)
    assert (st["owner"], st["owner_where"], st["owner_port"], st["owner_detail"], st["owner_files"]) == \
        ("", "", None, "", [])


def test_the_admin_devices_are_named_with_the_filter_off():
    fake = FakeAgent("client")
    st = fws.compose(_state(fake, enabled=False, admin_addrs=[], admins=["10.8.1.2"]), _port(22), None)
    assert st["admin_ips"] == ["10.8.1.2"]


async def test_the_section_is_one_batch_and_an_unseen_owner_does_not_drop_it():
    fake = FakeAgent("client")
    counting = Counting(fake)
    agent = AgentClient.connect(counting)
    fake.refuse("sshaccess.owner", "unavailable", {"via": "core", "detail": "DUMMY"})
    with scope("telegram:4242", None):
        st = await fws.view(agent, "test_bot")
    assert counting.trips == [("firewall.state", "sshaccess.port", "sshaccess.owner")]
    assert st["owner"] == "" and st["ssh_port"] == 2222


async def test_an_unread_filter_is_a_refusal_not_a_switched_off_filter():
    fake = FakeAgent("client")
    fake.refuse("firewall.state", "unavailable", {"via": "core", "op": "host_state", "code": "unavailable",
                                                  "why": "", "detail": ""})
    with scope("telegram:4242", None), pytest.raises(ApiError) as e:
        await fws.view(AgentClient.connect(fake))
    assert e.value.name == "unavailable"


# ── раздел почты ────────────────────────────────────────────────────────────

async def test_the_mail_section_is_one_batch_in_the_old_shapes():
    fake = FakeAgent("client")
    fake.answer("notify.mail.box", fake.samples["notify.mail.put"])
    fake.answer("notify.mail.last_check", CheckMark(state="fail", at="2026-01-01T00:00:00+00:00", detail="no"))
    fake.answer("settings.get", lambda keys: [Value(k, "int", "300") if k == mails.POLL else Value(k, "absent", "")
                                              for k in keys])
    counting = Counting(fake)
    with scope("telegram:4242", None):
        got = await mails.section(AgentClient.connect(counting))
    assert counting.trips == [("notify.mail.box", "notify.mail.last_check", "notify.mail.resume_where",
                               "settings.get")]
    assert got.acc.login == "bot@example.org" and got.last == ("fail", "2026-01-01T00:00:00+00:00", "no")
    assert got.held.get_int(mails.POLL, 60) == 300 and got.held.get_bool(mails.RESUME_ON, True) is True
    assert mails.last_of(CheckMark(state="none", at=None, detail="")) == ("", "", "")


async def test_a_check_without_a_box_is_a_failure_not_a_refusal():
    fake = FakeAgent("client")
    agent = AgentClient.connect(fake)
    with scope("telegram:4242", "1:1:a"):
        assert await mails.check(agent) is True
    fake.refuse("notify.mail.check", "failed", {"why": "no_box"})
    with scope("telegram:4242", "1:1:b"):
        assert await mails.check(agent) is False
    fake.refuse("notify.mail.check", "failed", {"why": "other"})
    with scope("telegram:4242", "1:1:c"), pytest.raises(ApiError):
        await mails.check(agent)


async def test_the_agent_of_the_event_is_taken_only_from_a_build_with_the_module():
    server = AgentClient.connect(FakeAgent("client"))
    gateway = AgentClient.connect(FakeAgent("gateway"))
    guest = AgentClient.connect(FakeAgent("guest"))
    assert mails.agent_of_event() is None and fws.agent_of_event() is None          # вне события
    assert await _in_event(server, lambda: _pair()) == (server, server)
    assert await _in_event(gateway, lambda: _pair()) == (None, None)
    assert await _in_event(guest, lambda: _pair()) == (guest, None)            # фильтра входа у гостя нет


async def _pair():
    return mails.agent_of_event(), fws.agent_of_event()
