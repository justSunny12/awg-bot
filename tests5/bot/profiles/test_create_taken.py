"""Срок мастера, пока первое нажатие ждёт агента: второе нажатие — молча, без главной рядом, и данных идущего
первого не трогает — его отказ оставляет мастер целым, и повтор срока заводит профиль. Срыв выпуска кода не отказом
агента (`MADE` уже есть) — мастер снова жив, повтор срока выпускает код тому же профилю, второго не заводит.

Цена ошибки: двойной тап срока стирает имя и лимиты — после отказа мастер приходится проходить заново; срыв выпуска
оставляет заведённый профиль без кода и без пути к нему из мастера.
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any

from awgbot.bot.callbacks import PeriodCB
from awgbot.bot.handlers.admin.profiles import invite
from awgbot.proto.errors import ApiError
from tests5.bot._agent import LIMIT_S, sockdir, until  # noqa: F401 — фикстура
from tests5.bot.profiles.test_create import _alerts, _dp, _press, _profile, _section, _wizard, mains  # noqa: F401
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


async def test_a_non_refusal_failure_of_the_issue_lets_the_repeat_issue_to_the_same_profile(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        people, users = await _section(s, monkeypatch)
        real = invite.issue
        failed: list[int] = []

        async def once(*args: Any, **kwargs: Any) -> Any:
            if not failed:
                failed.append(1)
                raise RuntimeError("issue")
            return await real(*args, **kwargs)
        monkeypatch.setattr(invite, "issue", once)
        dp = _dp(s)
        await _wizard(s, dp)
        try:
            await _press(s, dp, TERM)
        except RuntimeError:
            pass
        await _press(s, dp, TERM)
        assert len(people.calls_of("create")) == 1 and len(users.calls_of("invite")) == 1
        assert any("start=CDUMMY0001" in (m.text or "") for m in s.tg.sent if m.__api_method__ == "sendMessage")
