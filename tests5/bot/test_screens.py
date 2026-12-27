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

from awgbot.bot import middleware, screens
from awgbot.bot.place import Place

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
    assert asyncio.run(screens.render("dev", "5", role=middleware.ADMIN, place=Place(1))) == PARTS
    assert seen == [(5, {"role": "admin", "place": Place(1)})]


def test_builder_saying_no_is_none():
    async def build(ref, **ctx):
        return None

    screens.register("dev", build)
    assert asyncio.run(screens.render("dev", 9)) is None


@pytest.mark.broken_screen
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


# ── сборщик роли ────────────────────────────────────────────────────────────

def _named(name):
    async def build(ref, **ctx):
        return name, InlineKeyboardMarkup(inline_keyboard=[])
    return build


def test_the_builder_of_the_role_goes_before_the_common_one():
    screens.register("devices", _named("common"))
    screens.register("devices", _named("admin"), role=middleware.ADMIN)
    assert asyncio.run(screens.render("devices", 0, {"role": middleware.ADMIN}))[0] == "admin"
    assert asyncio.run(screens.render("devices", 0, role=middleware.ADMIN))[0] == "admin"


def test_a_role_without_its_own_builder_gets_the_common_one():
    screens.register("devices", _named("common"))
    screens.register("devices", _named("admin"), role=middleware.ADMIN)
    assert asyncio.run(screens.render("devices", 0, {"role": middleware.CLIENT}))[0] == "common"
    assert asyncio.run(screens.render("devices", 0))[0] == "common"


def test_a_role_never_gets_the_builder_of_another_role():
    """«✖️ Отмена» у пользователя не собирает экран администратора: общего нет — экрана нет."""
    called = []

    async def admin(ref, **ctx):
        called.append(ref)
        return PARTS

    screens.register("dev", admin, role=middleware.ADMIN)
    assert asyncio.run(screens.render("dev", 4, {"role": middleware.CLIENT})) is None
    assert asyncio.run(screens.render("dev", 4)) is None
    assert called == []


def test_a_second_builder_of_the_same_kind_and_role_is_refused():
    screens.register("dev", _named("admin"), role=middleware.ADMIN)
    screens.register("dev", _named("user"), role=middleware.CLIENT)
    screens.register("dev", _named("common"))
    with pytest.raises(ValueError):
        screens.register("dev", _named("again"), role=middleware.ADMIN)
    with pytest.raises(ValueError):
        screens.register("dev", _named("again"))
    assert asyncio.run(screens.render("dev", 0, {"role": middleware.ADMIN}))[0] == "admin"
