"""Привязка терминала хоста `cli:root` — за участником с ролью `admin` на каждом пути, который его заводит или меняет
ему привязки: заведение участника установки, код «первый» без участника установки и после него, назначение без кода
(сопряжение шлюза, сервер), коды «добавить» и «заменить», повторное назначение другим перечнем.

Цена ошибки: после назначения администратора аварийные команды терминала (код администратора, фильтр входа,
первое устройство) получают отказ ролью ровно тогда, когда бот недоступен; на шлюзе терминал теряет доступ к
своему агенту после подключения с сервера.
"""
from __future__ import annotations

import pytest

from ._make import subjects, tg
from .conftest import World

pytestmark = pytest.mark.unit

ROOT = ("cli", "root")


def _root_of_admin(w: World) -> None:
    admin = w.api.admin()
    assert admin is not None, "администратора нет"
    assert subjects(admin).count(ROOT) == 1, subjects(admin)


def test_the_installation_participant_holds_the_terminal(w):
    w.api.admin_ensure()
    _root_of_admin(w)


def test_the_first_code_without_an_installation_participant_gives_the_terminal_to_the_new_admin(w):
    w.claim(w.admin_code("first"), 1)
    _root_of_admin(w)
    assert ("telegram", "1") in subjects(w.api.admin())


def test_the_first_code_after_the_installation_participant_keeps_the_terminal_with_him(w):
    pid = w.api.admin_ensure().id
    w.claim(w.admin_code("first"), 1)
    assert w.api.admin().id == pid
    _root_of_admin(w)


@pytest.mark.parametrize("role", ["gateway", "server"])
def test_an_appointment_without_a_code_gives_the_terminal_to_the_admin(tmp_path, role):
    w = World(tmp_path, role=role)
    w.appoint([tg(1)])
    _root_of_admin(w)


@pytest.mark.parametrize("mode", ["add", "replace"])
def test_a_code_from_another_account_keeps_the_terminal(w, mode):
    w.claim(w.admin_code("first"), 1)
    w.claim(w.admin_code(mode), 2)
    _root_of_admin(w)
    tgs = [s for s in subjects(w.api.admin()) if s[0] == "telegram"]
    assert tgs == ([("telegram", "1"), ("telegram", "2")] if mode == "add" else [("telegram", "2")]), tgs


def test_replace_by_the_same_account_keeps_the_terminal(w):
    w.claim(w.admin_code("first"), 1)
    w.claim(w.admin_code("add"), 2)
    w.claim(w.admin_code("replace"), 1)
    _root_of_admin(w)
    assert [s for s in subjects(w.api.admin()) if s[0] == "telegram"] == [("telegram", "1")]


def test_a_second_appointment_with_another_list_keeps_the_terminal(tmp_path):
    w = World(tmp_path, role="gateway")
    w.appoint([tg(1)])
    w.appoint([tg(2)])
    _root_of_admin(w)
    assert [s for s in subjects(w.api.admin()) if s[0] == "telegram"] == [("telegram", "2")]
