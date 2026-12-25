"""Срок мастера, пока первое нажатие ждёт агента: второе нажатие — молча, без главной рядом, и данных идущего
первого не трогает — его отказ оставляет мастер целым, и повтор срока заводит профиль. Срыв выпуска кода не отказом
агента — на месте мастера карточка заведённого с причиной: код выпустит «🔁» на ней. Открытый тем временем другой
диалог заведение не закрывает.

Цена ошибки: двойной тап срока стирает имя и лимиты — после отказа мастер приходится проходить заново; срыв выпуска
оставляет заведённый профиль без кода и без пути к нему из мастера; ввод, начатый в новом диалоге, пропадает.
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any

from awgbot.bot import dialog, errors
from awgbot.bot.callbacks import PeriodCB
from awgbot.bot.handlers.admin.profiles import invite
from awgbot.proto.errors import ApiError
from tests5.bot._agent import LIMIT_S, sockdir, until  # noqa: F401 — фикстура
from tests5.bot.profiles.test_create import (P, UID, _alerts, _dialog, _dp, _press, _profile, _section, _wizard,  # noqa: F401
                                            mains)
from tests5.bot._entry import entry

TERM = PeriodCB(kind="year", ctx="create", ref=0, keep=1)


async def test_a_second_term_while_the_first_waits_keeps_the_wizard_for_the_repeat(sockdir, monkeypatch, mains):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        dp = _dp(s)
        await _wizard(s, dp)
        entered, go = threading.Event(), threading.Event()

        def held(**_: Any) -> Any:
            entered.set()
            go.wait(LIMIT_S)
            raise ApiError("busy", {})
        people.reset("create").answer_with("create", held).answer("create", _profile())
        first = asyncio.ensure_future(_press(s, dp, TERM))
        try:
            await until(entered.is_set)
            await _press(s, dp, TERM)
            assert _alerts(s) == [] and mains == [], "второе нажатие показало меню рядом с итогом первого"
        finally:
            go.set()
            await first
        await _press(s, dp, TERM)
        assert [(c["name"], c["device_limit"]) for c in people.calls_of("create")] == [("M", 3), ("M", 3)]
        assert len(users.calls_of("invite")) == 1


async def test_a_non_refusal_failure_of_the_issue_is_told_on_the_card(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)

        async def broken(*_: Any, **__: Any) -> Any:
            raise RuntimeError("issue")
        monkeypatch.setattr(invite, "issue", broken)
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, TERM)
        assert s.cards.shown == [P] and [m.text for m in _alerts(s)] == [errors.toast("internal")]
        assert len(people.calls_of("create")) == 1 and await _dialog(s, dp) == (None, {})


async def test_another_dialog_opened_while_the_profile_is_created_is_not_closed(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, _ = await _section(s, monkeypatch)
        dp = _dp(s)
        await _wizard(s, dp)
        entered, go = threading.Event(), threading.Event()

        def held(**_: Any) -> Any:
            entered.set()
            go.wait(LIMIT_S)
            return _profile()
        people.reset("create").answer_with("create", held)
        first = asyncio.ensure_future(_press(s, dp, TERM))
        try:
            await until(entered.is_set)
            await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), "other", 9)
        finally:
            go.set()
            await first
        assert (await _dialog(s, dp))[1][dialog.KEY] == "other:9"
