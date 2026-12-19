"""Таблица правил ролей по договорам модулей: кому и через какой вход открыты операции области «люди».

Цена ошибки: терминалу хоста открывается действие над людьми мимо администратора (назначить администратора
без кода, завести профиль), до назначения администратора терминал получает больше, чем нужно установщику,
а ключ API или иной вход возвращается в договор без решения — с ним и чужой доступ к агенту.
"""
from __future__ import annotations

import importlib
import typing

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.access import model as access_model
from awgbot.agent.access.model import ADAPTERS, ADMINS, ANY, CHAT, HANDS, TERMINAL, Rule, table
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity import model as identity_model
from awgbot.agent.roles import ORDER
from awgbot.proto.ops import kind_of, ops_of

AREA = ("access", "identity", "users", "devices", "blocks", "traffic", "subscription", "people")


def _rules(role: str) -> dict[str, Rule]:
    apis = {m: importlib.import_module(f"awgbot.agent.{m}.api").Api for m in ORDER[role]}   # type: ignore[index]
    return dict(table(apis))


@pytest.fixture(scope="module")
def server() -> dict[str, Rule]:
    return _rules("server")


@pytest.fixture(scope="module")
def gateway() -> dict[str, Rule]:
    return _rules("gateway")


def _kind(name: str) -> str:
    module, op = name.rsplit(".", 1)
    api = importlib.import_module(f"awgbot.agent.{module}.api").Api
    return kind_of(ops_of(api, module)[op])


def test_the_entries_are_only_the_chat_and_the_terminal():
    """Ключей API в выпуске нет: ни входа, ни набора «терминал и ключ», ни поставщика."""
    assert set(typing.get_args(access_model.Via)) == {"telegram", "cli"}, "у правила появился иной вход"
    assert set(typing.get_args(identity_model.Provider)) == {"telegram", "cli"}, "у привязки появился поставщик"
    assert not hasattr(access_model, "REMOTE"), "набор входа «терминал и ключ API» вернулся"
    assert not [n for n in dir(identity_model) if n.lower().startswith(("key", "apikey"))], "типы ключей API вернулись"
    names = set(ops_of(identity_api.Api, "identity"))
    assert not [n for n in names if "apikey" in n or n.startswith("key")], "операции ключей API вернулись"


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_every_rule_of_the_role_uses_only_the_chat_and_the_terminal(role, request):
    rules = request.getfixturevalue(role)
    assert {v for r in rules.values() for v in r.via} <= {"telegram", "cli"}


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_every_action_open_from_the_wire_names_its_entry(role, request):
    rules = request.getfixturevalue(role)
    empty = sorted(n for n, r in rules.items() if (r.roles or r.anyone) and not r.via and _kind(n) == "act")
    assert empty == [], f"действия с провода без входа: {empty}"


def test_the_terminal_gets_exactly_two_actions_of_the_area_on_the_server(server):
    """Терминалу из действий над людьми — код администратора и первое устройство администратора."""
    got = sorted(n for n, r in server.items()
                 if n.split(".")[0] in AREA and "cli" in r.via and _kind(n) == "act")
    assert got == ["identity.admin_code", "people.admin_bootstrap"]


def test_the_terminal_gets_only_the_admin_code_of_the_area_on_the_gateway(gateway):
    got = sorted(n for n, r in gateway.items()
                 if n.split(".")[0] in AREA and "cli" in r.via and _kind(n) == "act")
    assert got == ["identity.admin_code"]


def test_unclaimed_opens_only_what_appointing_the_first_admin_needs(server, gateway):
    """Пока администратора нет, терминалу — «назначен ли», первый код, первое устройство, токен бота и
    восстановление из резервной копии (на новом сервере — главный аварийный путь)."""
    assert sorted(n for n, r in server.items() if r.unclaimed) == [
        "backups.inspect", "backups.restore", "backups.restore_drop", "backups.restore_ready",
        "channels.telegram.adapter_on", "channels.telegram.adapter_put", "identity.admin", "identity.admin_code",
        "people.admin_bootstrap"]
    got = sorted(n for n, r in gateway.items() if r.unclaimed and n.split(".")[0] in AREA)
    assert got == ["identity.admin", "identity.admin_code"], "у шлюза до администратора открыто лишнее из области"


def test_the_actions_of_the_area_open_to_people_come_from_the_chat(server):
    """Действия пользователей и администратора — из чата бота, кроме двух терминальных."""
    terminal = {"identity.admin_code", "people.admin_bootstrap"}
    odd = sorted(n for n, r in server.items()
                 if n.split(".")[0] in AREA and _kind(n) == "act" and (r.roles or r.anyone)
                 and n not in terminal and r.via != CHAT)
    assert odd == [], f"действия области не только из чата: {odd}"


# ── правила access и identity по договору ────────────────────────────────────

def test_access_rules(server):
    assert server["access.whoami"] == Rule(anyone=True), "«кто я» открыто не любому актору"
    assert server["access.changed"] == Rule(), "сигнал смены доступа открыт с провода"
    assert set(access_api.SERVED["server"]) == set(access_api.SERVED["gateway"]) == {"whoami", "changed"}


@pytest.mark.parametrize("op", ["get", "stale"])
def test_identity_reads_are_for_the_admin_through_any_entry_and_for_the_adapter(server, op):
    got = server[f"identity.{op}"]
    assert got.roles == ADMINS | ADAPTERS and got.via == ANY and not got.unclaimed, \
        f"identity.{op}: чтение открыто не администратору любым входом и адаптеру"


def test_identity_admin_is_open_to_the_terminal_before_the_admin(server):
    assert server["identity.admin"] == Rule(roles=ADMINS | ADAPTERS, unclaimed=True)


def test_the_admin_code_is_issued_only_from_the_terminal(server):
    assert server["identity.admin_code"] == Rule(roles=ADMINS, via=TERMINAL, unclaimed=True)


def test_a_code_is_presented_by_anyone_from_the_chat(server):
    assert server["identity.claim"] == Rule(anyone=True, via=CHAT)


def test_the_seen_mark_is_put_by_people_and_by_the_adapter_from_the_chat(server):
    assert server["identity.seen"] == Rule(roles=HANDS | ADAPTERS, via=CHAT)


def test_the_label_refresh_is_for_the_adapter_from_the_chat(server):
    assert server["identity.label_refresh"] == Rule(roles=ADAPTERS, via=CHAT)


@pytest.mark.parametrize("op", ["of_binding", "code_issue", "code_drop", "code_retarget", "code_live", "codes_live",
                                "admin_ensure", "admin_put", "participant_drop"])
def test_identity_operations_for_modules_only_are_internal(server, gateway, op):
    """`admin_put` с провода — назначение администратора без кода: на сервере его назначает только код."""
    for rules in (server, gateway):
        assert rules[f"identity.{op}"] == Rule(), f"identity.{op} открыта с провода"


def test_identity_serves_everything_on_the_server_and_no_chat_operation_on_the_gateway():
    """Своего бота у шлюза нет: людям из чата там ходить некуда — остаётся сверка актора вызова и администратор."""
    assert set(identity_api.SERVED["server"]) == set(ops_of(identity_api.Api, "identity"))
    assert set(identity_api.SERVED["gateway"]) == {"of_binding", "admin", "admin_put"}


def test_the_adapter_role_is_not_among_the_roles_of_people():
    assert "adapter" not in HANDS, "роль цикла интерфейса досталась бы человеку"
    assert ADAPTERS == frozenset({"adapter"})
