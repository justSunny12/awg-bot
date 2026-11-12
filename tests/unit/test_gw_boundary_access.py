"""Граница шлюза в правах: сервер — не клиент операций шлюза.

- В реестре владения, политике прав, классах клиентов и формах актора нет
  ни актора `link:*`, ни класса клиента «сервер» или «канал», ни поля
  `grant.link`: канал конфигурации не становится транспортом операций.
- Каждая операция шлюза (`gw.*`) — только администратору шлюза и только через
  чат бота шлюза и терминал шлюза; в реестре владения её классы — только бот и
  терминал.

Цена ошибки: класс «сервер» или актор канала — сервер зовёт на шлюзе ответ на
вопрос или восстановление обвязки сам, и человек шлюза узнаёт об этом по факту;
операция шлюза без ограничения поставщика открыта ключу API, а значит и любому,
у кого он утёк; роль шире администратора — пользователь VPN решает, кому верит
шлюз.

Сторожа проверены на подложенных нарушениях — сами по себе, без правки кода.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.agent import serve
from awgbot.agent.access.model import Via
from awgbot.agent.access.policy import ADMINS, POLICY, STAFF, Rule
from awgbot.agent.gw.api import Api as GwApi
from awgbot.agent.identity.rows import PROVIDERS
from awgbot.core import server as core_server
from awgbot.proto import owners
from awgbot.proto.ops import ops_of
from awgbot.proto.types import SHAPES, Actor

pytestmark = pytest.mark.unit

NOT_CLASSES = frozenset({"server", "link"})            # сервер для шлюза не клиент, канал — не транспорт
GW_ROLES = frozenset({"admin"})
GW_VIA = frozenset({"telegram", "cli"})                # чат бота шлюза и терминал шлюза
GW_CLASSES = frozenset({"bot", "cli"})                 # классы клиентов агента шлюза в реестре


def link_traces(reg: owners.Registry) -> list[str]:
    """Следы канала как клиента в реестре: класс «сервер»/«канал» у операции или в `grant`."""
    found: list[str] = []
    for kind in owners.KINDS:
        for rec in reg.of_kind(kind):
            for cls in sorted(rec.clients & NOT_CLASSES):
                found.append(f'[{kind}."{rec.name}"].clients: {cls}')
            for cls in sorted(set(rec.grants) & NOT_CLASSES):
                found.append(f'[{kind}."{rec.name}"].grant.{cls}')
    return found


def gw_rule_faults(policy: typing.Mapping[str, Rule], ops: typing.Iterable[str]) -> list[str]:
    """Нарушения правила «операции шлюза — администратору, через чат бота шлюза и терминал»."""
    faults: list[str] = []
    names = sorted(set(ops) | {op for op in policy if op.split(".", 1)[0] == "gw"})
    for op in names:
        rule = policy.get(op)
        if rule is None:
            faults.append(f"{op}: записи в политике нет")
            continue
        if rule.roles != GW_ROLES:
            faults.append(f"{op}: роли {sorted(rule.roles)}")
        if rule.via != GW_VIA:
            faults.append(f"{op}: поставщики {sorted(rule.via) or 'любые'}")
        if rule.anyone or rule.unclaimed:
            faults.append(f"{op}: открыта без роли (anyone={rule.anyone}, unclaimed={rule.unclaimed})")
    return faults


def gw_registry_faults(reg: owners.Registry) -> list[str]:
    return [f'[op."{rec.name}"].clients: {sorted(rec.clients)}' for rec in reg.of_kind("op")
            if rec.name.split(".", 1)[0] == "gw" and not rec.clients <= GW_CLASSES]


def _gw_ops() -> list[str]:
    return [f"gw.{name}" for name in ops_of(GwApi, "gw")]


# ── канал не клиент ──────────────────────────────────────────────────────────

def test_the_delivered_registry_has_no_server_or_link_client_class():
    found = link_traces(owners.load())
    assert found == [], f"в реестре владения канал или сервер записан клиентом: {found}"


def test_no_dispatcher_of_a_part_admits_a_server_or_link_class():
    """Классы клиентов агента и службы хоста — без сервера и канала."""
    assert not serve.CLASSES & NOT_CLASSES, serve.CLASSES
    assert not set(serve.PARTS) & NOT_CLASSES and not set(serve.ACTORS) & NOT_CLASSES, (serve.PARTS, serve.ACTORS)
    assert not core_server.CLASSES & NOT_CLASSES, core_server.CLASSES


@pytest.mark.parametrize("actor", ["link:1", "link:gw1", "link:root", "server:1", "server:root"])
def test_an_actor_of_the_channel_has_no_form(actor):
    """Актора канала или сервера на проводе не бывает: форма его отвергает."""
    assert SHAPES[Actor]("cli:root") and SHAPES[Actor]("telegram:42"), "сама проверка формы актора сломана"
    assert not SHAPES[Actor](actor), f"{actor!r} принят формой актора"


def test_no_identity_provider_and_no_policy_route_is_the_channel():
    assert not set(PROVIDERS) & NOT_CLASSES, sorted(PROVIDERS)
    assert not set(typing.get_args(Via)) & NOT_CLASSES, typing.get_args(Via)
    routes = {via for rule in POLICY.values() for via in rule.via}
    assert not routes & NOT_CLASSES, sorted(routes)


def test_the_registry_check_sees_a_planted_server_class_and_link_grant(monkeypatch):
    """Подложенный класс «сервер» у операции и `grant.link` у интерфейса видны,
    даже если загрузчик реестра перестанет их отвергать сам."""
    monkeypatch.setattr(owners, "NO_CLASSES", frozenset())
    reg = owners.parse('[op."gw.answer"]\nowner = "agent.gw"\nclients = ["cli", "server"]\n'
                       '[iface."awglink"]\nowner = "core.link"\ngrant.link = ["iface.show"]\n')
    assert sorted(link_traces(reg)) == ['[iface."awglink"].grant.link', '[op."gw.answer"].clients: server'], (
        link_traces(reg))


# ── операции шлюза закрыты для сервера ───────────────────────────────────────

def test_the_gateway_contract_has_operations_and_all_of_them_are_in_the_policy():
    ops = _gw_ops()
    assert ops, "у договора шлюза не нашлось операций — сторож прошёл бы даром"
    missing = [op for op in ops if op not in POLICY]
    assert missing == [], f"операции шлюза без записи в политике: {missing}"


def test_every_gateway_operation_is_for_the_gateway_administrator_through_its_bot_and_terminal():
    faults = gw_rule_faults(POLICY, _gw_ops())
    assert faults == [], f"операция шлюза открыта шире администратора шлюза в чате бота и терминале: {faults}"


def test_every_gateway_operation_in_the_registry_is_for_the_bot_and_the_terminal_only():
    faults = gw_registry_faults(owners.load())
    assert faults == [], f"операция шлюза открыта в реестре иным классам: {faults}"


def test_the_policy_check_sees_every_planted_widening():
    planted = {
        "gw.answer": Rule(roles=STAFF, via=GW_VIA),                                  # администратор второго сервера
        "gw.repair": Rule(roles=ADMINS),                                             # любой поставщик
        "gw.health": Rule(roles=ADMINS, via=frozenset({"telegram", "cli", "apikey"})),
        "gw.questions": Rule(roles=ADMINS, via=GW_VIA, anyone=True),
    }
    faults = gw_rule_faults(planted, ["gw.answer", "gw.repair", "gw.health", "gw.questions", "gw.ssh"])
    assert len(faults) == 5, faults
    assert any(f.startswith("gw.ssh:") for f in faults), "операция договора без записи не названа"


def test_the_registry_check_sees_a_planted_foreign_class():
    reg = owners.parse('[op."gw.repair"]\nowner = "agent.gw"\nclients = ["cli", "apikey"]\n'
                       '[op."gw.answer"]\nowner = "agent.gw"\nclients = ["bot", "cli"]\n')
    assert gw_registry_faults(reg) == ['[op."gw.repair"].clients: [\'apikey\', \'cli\']'], gw_registry_faults(reg)
