"""Вид профиля у администратора над ответами агента: прежние имена полей и отметка профиля администратора.

- вид — те же значения, что вид пользователя из тех же ответов, и `admin` из ответа модуля профилей;
- имя профиля администратора в тексте — простым текстом и по отметке ответа агента, где номера
  аккаунта нет; прочих — ссылкой на карточку, как прежде; прежний профиль судится как прежде;
- имя бота для ссылок: бот не ответил или его нет — без ссылок, а не падение экрана.

Цена ошибки: вид, разошедшийся с видом пользователя, — экран администратора и пользователя об одном
профиле показывают разное; профиль администратора ссылкой — на карточку, которой нет.
"""
from __future__ import annotations

from dataclasses import fields, replace
from types import SimpleNamespace

import pytest

from awgbot.bot.screens import profile as pv
from awgbot.bot.screens import profiles as pf
from awgbot.common import config
from awgbot.proto.errors import ApiError
from awgbot.util.textfmt.base import profile_link
from tests.fakeagent_samples import subscription, traffic, users

pytestmark = pytest.mark.unit

BOT = "awg_test_bot"


def _view(**owned):
    profile = replace(users.OWNED, **owned)
    return pf.view_of(profile, subscription.SAMPLES["get"], traffic.SAMPLES["month"])


def test_the_view_has_the_fields_of_the_user_view_and_the_admin_mark():
    got = _view()
    base = pv.view(users.OWNED, subscription.SAMPLES["get"], traffic.SAMPLES["month"])
    assert {f.name: getattr(got, f.name) for f in fields(base)} == {f.name: getattr(base, f.name) for f in fields(base)}
    assert got.admin is False and _view(admin=True).admin is True
    assert got.effective_period_end == base.effective_period_end and got.is_paused == base.is_paused


def test_the_admin_profile_is_plain_text_by_the_mark_of_the_agent():
    assert profile_link(_view(admin=True), BOT) == "Vera"
    assert profile_link(users.ADMIN_PROFILE, BOT) == "Admin"
    assert f"start=cl-{users.OWNED.id}" in profile_link(_view(), BOT)
    assert f"start=cl-{users.OWNED.id}" in profile_link(users.OWNED, BOT)


def test_a_legacy_profile_is_judged_by_its_account_as_before():
    legacy = SimpleNamespace(id=5, name="Ann", tg_id=config.ADMIN_ID)
    assert profile_link(legacy, BOT) == "Ann"
    assert "cl-5" in profile_link(SimpleNamespace(id=5, name="Ann", tg_id=config.ADMIN_ID + 1), BOT)


async def test_the_bot_name_without_an_answer_is_empty():
    class Silent:
        async def me(self):
            raise RuntimeError("нет сети")

    class Named:
        async def me(self):
            return SimpleNamespace(username=BOT)
    assert await pf.bot_name(None) == "" and await pf.bot_name(Silent()) == ""
    assert await pf.bot_name(Named()) == BOT


@pytest.mark.parametrize("name, data, gone", [
    ("denied", {"why": "role"}, True), ("failed", {"why": "no_profile"}, True),
    ("failed", {"why": "no_device"}, False), ("busy", {}, False)])
def test_only_a_missing_profile_or_a_refused_role_is_no_profile(name, data, gone):
    assert pf.gone(ApiError(name, data)) is gone
