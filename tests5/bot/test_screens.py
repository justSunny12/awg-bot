"""Реестр экранов: вид → сборщик.

Свойства: незарегистрированный вид и сборщик, сказавший «нет», — `None`; упавший сборщик — `None` и
строка журнала, ошибка наружу не уходит; второй сборщик того же вида — отказ регистрации; сборщик
получает параметр экрана числом и контекст вызывающего как есть.

Цена ошибки: возврат после ввода падает вместо главной; второй раздел молча подменяет чужой экран.
"""
from __future__ import annotations

import asyncio
import logging

import pytest
from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import screens

PARTS = ("text", InlineKeyboardMarkup(inline_keyboard=[]))


@pytest.fixture(autouse=True)
def _empty(monkeypatch):
    monkeypatch.setattr(screens, "_BUILDERS", {})


def test_unknown_kind_is_none():
    assert asyncio.run(screens.render("main")) is None


def test_builder_gets_ref_and_context():
    seen = []

    async def build(ref, **ctx):
        seen.append((ref, ctx))
        return PARTS

    screens.register("dev", build)
    assert asyncio.run(screens.render("dev", "5", role="admin", chat_id=1)) == PARTS
    assert seen == [(5, {"role": "admin", "chat_id": 1})]


def test_builder_saying_no_is_none():
    async def build(ref, **ctx):
        return None

    screens.register("dev", build)
    assert asyncio.run(screens.render("dev", 9)) is None


def test_failing_builder_is_none_and_logged(caplog):
    async def build(ref, **ctx):
        raise KeyError("boom")

    screens.register("dev", build)
    with caplog.at_level(logging.WARNING, logger=screens.__name__):
        assert asyncio.run(screens.render("dev", 3)) is None
    assert [r for r in caplog.records if r.name == screens.__name__ and "dev" in r.getMessage()]


def test_cancellation_is_not_swallowed():
    """Отмена задачи — не «экран не собрался»: она проходит наружу."""
    async def build(ref, **ctx):
        raise asyncio.CancelledError

    screens.register("dev", build)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(screens.render("dev"))


def test_second_builder_of_a_kind_is_refused():
    async def build(ref, **ctx):
        return PARTS

    screens.register("main", build)
    with pytest.raises(ValueError):
        screens.register("main", build)
    assert asyncio.run(screens.render("main")) == PARTS
