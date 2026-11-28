"""Объявления модулей сервера читаются до создания модулей: из них ядро собирает схему базы, таблицу правил,
настройки роли и каталог событий.

Цена ошибки: объявление не того вида (договор шлюза вместо полной формы, схема без таблиц модуля, модуль без
событий) молча отрезает у сервера таблицы и события модуля — база создаётся без них, событие отказывает на выпуске;
операция без правила — сборка падает на живом сервере; ключ настройки или имя события у двух модулей — один
из владельцев теряет свои.
"""
from __future__ import annotations

import pytest

from awgbot.agent import roles
from awgbot.agent.access import model as access_model
from awgbot.agent.settings import model as settings_model
from awgbot.proto.ops import ops_of
from tests5.kit.db import module_def

FOUND = roles.defs("server")
BY_NAME = {d.name: d for d in FOUND}


def test_the_server_declares_exactly_its_order():
    assert tuple(d.name for d in FOUND) == roles.SERVER_ORDER


@pytest.mark.parametrize("name", roles.SERVER_ORDER)
def test_each_declaration_is_the_layout_of_its_package(name):
    """Модель, договор, схема и события — те же объекты, что выводятся по раскладке пакета модуля."""
    have, want = BY_NAME[name], module_def(name)
    assert have.name == want.name
    for part in ("model", "api", "schema", "events"):
        assert getattr(have, part) is getattr(want, part), f"{name}: {part} не тот, что у пакета"


@pytest.mark.parametrize("name", ["peers", "sshaccess", "firewall"])
def test_shared_contracts_have_their_own_form_on_the_server(name):
    """На шлюзе эти имена — объявления договора без своих таблиц и событий; на сервере — полная форма."""
    gateway = {d.name: d for d in roles.defs("gateway")}[name]
    assert BY_NAME[name] is not gateway
    assert BY_NAME[name].events is not None and gateway.events is None, name


def test_the_rule_table_builds_and_covers_every_operation():
    rules = access_model.table(roles._apis(FOUND))
    want = {f"{d.name}.{op}" for d in FOUND for op in ops_of(d.api.Api, d.name)}
    assert want, "у сервера ни одной операции — проверка смотрит не туда"
    assert not want - set(rules), "операция без правила: " + ", ".join(sorted(want - set(rules)))
    assert not set(rules) - want, "правило без операции: " + ", ".join(sorted(set(rules) - want))


def test_settings_of_the_server_have_no_repeated_key():
    declared = settings_model.collect(roles._models(FOUND))
    keys = [d.key for d in declared]
    assert keys and len(keys) == len(set(keys))
    own = {d.key for m in roles._models(FOUND) for d in getattr(m, "SETTINGS", ())}
    assert own <= set(keys), "настройка модуля не попала в таблицу роли"


def test_event_names_are_not_shared_between_modules():
    owner: dict[str, str] = {}
    twice = []
    for d in FOUND:
        for name in getattr(d.events, "EMITS", ()):
            if name in owner:
                twice.append(f"{name}: {owner[name]} и {d.name}")
            owner.setdefault(name, d.name)
    assert owner, "ни одного события у сервера — проверка смотрит не туда"
    assert not twice, "событие у двух модулей: " + "; ".join(twice)


def test_every_declaration_serves_the_server():
    missing = [d.name for d in FOUND if "server" not in d.api.SERVED]
    assert not missing, "без SERVED сервера: " + ", ".join(missing)
    wide = {d.name: sorted(set(d.api.SERVED["server"]) - set(ops_of(d.api.Api, d.name))) for d in FOUND}
    assert not {k: v for k, v in wide.items() if v}, f"SERVED сервера шире договора: {wide}"
