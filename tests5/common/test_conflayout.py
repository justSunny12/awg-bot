"""Таблица раскладки настроек: у каждого объявленного ключа строка в файл его объявления, строк без
объявленного ключа нет, поиск файла по ключу отказывает на широком и незнакомом ключе.

Цена ошибки: строка без объявления — шаблон и резервная копия несут ключ, которого никто не читает;
объявленный ключ без строки или со строкой в другой файл — запись с экрана и правка руками ложатся
в разные файлы, а ядро читает только один из них.
"""
from __future__ import annotations

import pytest

from awgbot.agent import roles
from awgbot.agent.settings.model import Setting, collect
from awgbot.common import conflayout
from tests5.common._declared import declared


@pytest.fixture(scope="module")
def decls():
    return declared()


def test_every_declared_key_has_a_row_leading_to_the_file_of_its_declaration(decls):
    assert len(decls) >= 80, "объявлений почти нет — сбор устарел"
    wrong = []
    for key, decl in sorted(decls.items()):
        try:
            name, _ = conflayout.locate(key)
        except KeyError:
            wrong.append(f"{key}: строки нет")
            continue
        if name != decl.file:
            wrong.append(f"{key}: строка ведёт в {name}, объявление — в {decl.file}")
    assert wrong == []


def test_every_row_covers_a_declared_key(decls):
    keys = list(decls)
    idle = [row for row in conflayout.ROWS
            if not any(k.partition(".")[0] == row[0] and conflayout._covers(row[1], k.partition(".")[2])
                       for k in keys)]
    assert idle == []


def test_roles_have_no_secret_settings_or_secret_file():
    assert not hasattr(Setting, "secret")
    for role in ("server", "gateway"):
        declarations = collect(tuple(d.model for d in roles.defs(role)))
        assert declarations
        assert all(not hasattr(d, "secret") for d in declarations)
    assert "agent/secrets.env" not in conflayout.files()


def test_locate_finds_the_file_and_the_path_of_a_section_and_of_a_whole_file():
    assert conflayout.locate("app.routing.failover.enabled") == ("agent/gateways.yaml", "routing.failover.enabled")
    assert conflayout.locate("app.routing.enabled") == ("agent/routing.yaml", "routing.enabled")
    assert conflayout.locate("limits.traffic_bonus_gb") == ("agent/limits.yaml", "traffic_bonus_gb")
    assert conflayout.locate("quiet_hours.quiet_hours_start") == ("agent/notifications.yaml",
                                                                 "quiet_hours.quiet_hours_start")


@pytest.mark.parametrize("key", ["app.routing", "app.nothing_here", "bot_identity.name", "nostem.x", "app", ""])
def test_locate_refuses_a_key_wider_than_a_row_or_without_a_row(key):
    with pytest.raises(KeyError):
        conflayout.locate(key)


def test_the_files_are_the_agents_only_and_the_stems_of_a_file_are_named():
    names = conflayout.files()
    assert names and all(n.startswith("agent/") for n in names), names
    assert conflayout.files("limits") == ("agent/limits.yaml",)
    assert conflayout.stems_of("agent/notifications.yaml") == ("quiet_hours", "notifications")
    assert conflayout.stems_of("bot/display.yaml") == ()
