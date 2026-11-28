"""Подмена своего выпуска на время теста: доходит до модулей, читающих выпуск, и откатывается целиком."""
from __future__ import annotations

import pytest

from awgbot.proto import release
from tests5.kit import release_as

pytestmark = pytest.mark.unit

TREE = (release.VERSION, release.LINE)


def test_the_version_is_set_and_the_line_stays(monkeypatch):
    release_as(monkeypatch, "5.0.7")
    assert (release.VERSION, release.LINE) == ("5.0.7", TREE[1])


def test_the_line_is_set_when_named(monkeypatch):
    release_as(monkeypatch, "6.0.1", line="6.0.0")
    assert (release.VERSION, release.LINE) == ("6.0.1", "6.0.0")


def test_undo_brings_back_the_release_of_the_tree(monkeypatch):
    release_as(monkeypatch, "5.0.7", line="6.0.0")
    monkeypatch.undo()
    assert (release.VERSION, release.LINE) == TREE


def test_a_reading_module_sees_the_set_release_and_then_the_tree_one(monkeypatch):
    """Модуль агента читает выпуск через тот же объект модуля: подмена видна ему сразу, откат — тоже."""
    from awgbot.agent.gw.upd import ack
    release_as(monkeypatch, "5.0.7")
    assert ack.own_release.VERSION == "5.0.7"
    monkeypatch.undo()
    assert ack.own_release.VERSION == TREE[0]
