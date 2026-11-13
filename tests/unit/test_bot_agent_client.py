"""Клиент агента в боте (awgbot/bot/agent/client.py, batch.py) на подставном транспорте.

- модули клиента — по возможностям сборки: сервер, гостевой экземпляр (без порта входа и файервола),
  сборка без переезда, копий или пары, шлюз; модуля, которого нет, нет и атрибута;
- привет: бот называет себя адаптером `telegram`, возможности — из ответа; агент не ответил на
  привет — `AgentDown`, отказал — `ApiError`;
- актор каждого вызова — из области события; ключ — только у действий, по порядку действий
  обработки; явный ключ `options` — главнее; вне области — ни актора, ни ключа;
- отказ транспорта (соединения нет, не ушло, оборвалось после отправки, вышел срок ответа) —
  `AgentDown`; отказ агента, в том числе `unavailable` его соседа и срок элемента пачки, — `ApiError`;
- пачка: одним обходом, от актора области, срок — наибольший у её чтений; действие в пачке, больше
  64 чтений — ошибка кода бота, до транспорта; отказ чтения — первый по порядку `ApiError`, с
  `partial` — на месте ответа; пачка не дошла — `AgentDown`.

Цена ошибки: модуль, которого в сборке нет, выглядел бы живым и отвечал `unknown_op` в бою; ключ на
чтении сдвигал бы номер действия при повторе, и двойное нажатие исполнилось бы дважды; молчание
агента, принятое за его отказ, показало бы человеку причину, которой не было.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.bot.agent import AgentClient, AgentDown, ApiError, down, modules_of, scope
from awgbot.proto.client import options
from awgbot.proto.errors import RemoteError
from awgbot.proto.hello import Welcome
from tests.botagent import ROLE_CAPS

pytestmark = pytest.mark.unit

SERVER = {"identity", "access", "users", "devices", "blocks", "configs", "peers", "subscription", "mail", "eventq", "traffic",
          "resolver", "sshaccess", "health", "firewall", "migration", "backups", "updates", "reserve", "routing",
          "settings", "slots"}
REPAIRED = {"ok": True}


class _Wire:
    """Подставной транспорт: записывает вызовы, отвечает заданным."""

    via = "agent"

    def __init__(self, caps=("gateway",), *, error: ApiError | None = None, batch: list[Any] | None = None):
        self.caps = tuple(caps)
        self.error = error
        self.batch = batch
        self.calls: list[tuple[str, dict, str | None, str | None, int | None]] = []
        self.batches: list[tuple[list, str | None, int | None]] = []
        self.said: list[str] = []

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        self.calls.append((method, dict(params or {}), actor, idem, dl))
        if self.error is not None:
            raise self.error
        return ({"gw.questions": [], "gw.repair": REPAIRED}.get(method), [])

    def call_batch(self, calls, *, actor=None, dl=None):
        self.batches.append((list(calls), actor, dl))
        if self.error is not None:
            raise self.error
        return list(self.batch or [])

    def hello(self, *, role="", adapter=""):
        self.said.append(adapter)
        if self.error is not None:
            raise self.error
        return Welcome("5.0.0", "b", "agent", self.caps)


# ── модули сборки ───────────────────────────────────────────────────────────

def test_the_modules_follow_the_capabilities_of_the_build():
    assert set(modules_of(ROLE_CAPS["client"])) == SERVER
    assert set(modules_of(ROLE_CAPS["guest"])) == SERVER - {"sshaccess", "firewall"}
    assert set(modules_of(("reserve", "slots"))) == SERVER - {"migration", "backups"}
    assert set(modules_of(ROLE_CAPS["gateway"])) == {"identity", "access", "gw", "eventq", "settings"}
    assert modules_of(ROLE_CAPS["client"])["mail"][0] == "notify.mail"


def test_a_module_absent_from_the_build_is_no_attribute():
    guest = AgentClient(_Wire(), ROLE_CAPS["guest"])
    assert guest.modules == SERVER - {"sshaccess", "firewall"}
    with pytest.raises(AttributeError):
        guest.firewall
    with pytest.raises(AttributeError):
        AgentClient(_Wire(), ROLE_CAPS["gateway"]).devices
    assert hasattr(guest, "devices") and not hasattr(guest, "firewall")


def test_connect_greets_as_the_telegram_adapter_and_takes_the_capabilities():
    wire = _Wire(("gateway",))
    client = AgentClient.connect(wire)
    assert wire.said == ["telegram"] and client.caps == frozenset({"gateway"})


def test_connect_tells_silence_from_refusal():
    with pytest.raises(AgentDown):
        AgentClient.connect(_Wire(error=RemoteError("unavailable", {"why": "connect"}, via="agent")))
    with pytest.raises(ApiError) as e:
        AgentClient.connect(_Wire(error=RemoteError("version", {"v": "5.0.1"}, via="agent")))
    assert not isinstance(e.value, AgentDown) and e.value.name == "version"


# ── актор и ключ ────────────────────────────────────────────────────────────

async def test_actor_from_the_scope_and_keys_only_on_actions_in_order():
    wire = _Wire()
    client = AgentClient(wire, ("gateway",))
    with scope("telegram:5", "9:41:x"):
        assert await client.gw.questions() == []
        first = await client.gw.repair()
        await client.gw.questions()
        await client.gw.repair()
    assert first.ok is True
    assert [(m, a, k) for m, _p, a, k, _dl in wire.calls] == [
        ("gw.questions", "telegram:5", None), ("gw.repair", "telegram:5", "9:41:x.1"),
        ("gw.questions", "telegram:5", None), ("gw.repair", "telegram:5", "9:41:x.2")]


async def test_an_explicit_key_wins_and_outside_a_scope_there_is_no_actor():
    wire = _Wire()
    client = AgentClient(wire, ("gateway",))
    with scope("telegram:5", "k"):
        with options(idem="own"):
            await client.gw.repair()
    await client.gw.repair()
    assert [(a, k) for _m, _p, a, k, _dl in wire.calls] == [("telegram:5", "own"), (None, None)]


# ── отказы ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, data", [("unavailable", {"why": "connect"}), ("unavailable", {"why": "unsent"}),
                                        ("unavailable", {"why": "io", "op": "gw.repair"}),
                                        ("unavailable", {"why": "absent"}), ("timeout", {"why": "io"})])
async def test_transport_failures_are_agent_down(name, data):
    error = RemoteError(name, data, via="agent")
    assert down(error)
    client = AgentClient(_Wire(error=error), ("gateway",))
    with pytest.raises(AgentDown) as e:
        await client.gw.repair()
    assert e.value.cause is error
    with pytest.raises(AgentDown):
        await client.batch(client.gw.questions.call())


@pytest.mark.parametrize("name, data", [("unavailable", {"via": "core", "code": "timeout"}),
                                        ("failed", {"why": "no_device"}), ("denied", {"why": "actor"}),
                                        ("timeout", {"op": "gw.health"}), ("busy", {"retry": True})])
async def test_refusals_of_the_agent_stay_api_errors(name, data):
    error = RemoteError(name, data, via="agent")
    assert not down(error)
    with pytest.raises(ApiError) as e:
        await AgentClient(_Wire(error=error), ("gateway",)).gw.repair()
    assert e.value is error


# ── пачка ───────────────────────────────────────────────────────────────────

async def test_a_batch_is_one_round_from_the_actor_of_the_scope():
    wire = _Wire(batch=[[], {"link_up": True, "handshake_age_s": None, "egress_ok": None, "checks": [],
                             "at": "2026-01-01T00:00:00+00:00"}])
    client = AgentClient(wire, ("gateway",))
    with scope("telegram:5", "k"):
        questions, health = await client.batch(client.gw.questions.call(), client.gw.health.call())
    assert questions == [] and health.link_up is True
    assert len(wire.batches) == 1 and not wire.calls
    sent, actor, dl = wire.batches[0]
    assert [m for m, _p in sent] == ["gw.questions", "gw.health"] and actor == "telegram:5"
    assert dl == max(client.gw.questions.call().dl, client.gw.health.call().dl)


async def test_an_action_in_a_batch_or_an_oversized_batch_never_leaves():
    wire = _Wire()
    client = AgentClient(wire, ("gateway",))
    with pytest.raises(ValueError):
        await client.batch(client.gw.questions.call(), client.gw.repair.call())
    with pytest.raises(ValueError):
        await client.batch(*[client.gw.questions.call()] * 65)
    assert await client.batch() == []
    assert not wire.batches


async def test_a_refused_read_raises_the_first_refusal_or_stays_in_place():
    refused = RemoteError("denied", {"why": "role"}, via="agent")
    later = RemoteError("failed", {"why": "x"}, via="agent")
    wire = _Wire(batch=[[], refused, later])
    client = AgentClient(wire, ("gateway",))
    calls = [client.gw.questions.call(), client.gw.questions.call(), client.gw.questions.call()]
    with pytest.raises(ApiError) as e:
        await client.batch(*calls)
    assert e.value is refused
    assert await client.batch(*calls, partial=True) == [[], refused, later]


async def test_an_answer_off_the_signature_in_a_batch_is_a_refusal():
    wire = _Wire(batch=[{"not": "a list"}])
    client = AgentClient(wire, ("gateway",))
    with pytest.raises(ApiError) as e:
        await client.batch(client.gw.questions.call())
    assert (e.value.name, e.value.data["why"]) == ("internal", "result_signature")
