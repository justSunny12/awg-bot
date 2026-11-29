"""Сессия Bot API бота (`bot/tg/session.py`): короткий таймаут соединения и повтор неудачного connect.

Цена ошибки: без короткого connect каждое зависшее соединение с Telegram держит кнопку или уведомление минуту;
повтор не того класса ошибок — дважды отправленное сообщение (запрос уже ушёл) или проглоченная ошибка Bot API;
сессия без AF_INET на шлюзе — попытка по v6 в никуда через v4-туннель.
"""
from __future__ import annotations

import asyncio
import socket
import sys
from typing import Any

import aiohttp
import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import GetMe

from awgbot.bot.tg import session as tg_session
from awgbot.common import timeouts
from tests5.kit.tg import connect_refused

TOKEN = "4242:" + "DUMMY" * 5


class _Api:
    """Подмена базового `make_request`: очередь исходов по попыткам. Исход — исключение (с причиной в
    `__cause__`, как это делает aiogram через `raise … from`) или значение. Копит переданные таймауты."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.timeouts: list[Any] = []
        api = self

        async def _make_request(session: Any, bot: Any, method: Any, timeout: Any = None) -> Any:
            api.timeouts.append(timeout)
            out = api.outcomes.pop(0)
            if isinstance(out, BaseException):
                cause = getattr(out, "_cause", None)
                if cause is not None:
                    raise out from cause
                raise out
            return out

        monkeypatch.setattr(AiohttpSession, "make_request", _make_request)
        monkeypatch.setattr(tg_session, "RETRY_PAUSE_S", 0)

    @property
    def calls(self) -> int:
        return len(self.timeouts)


def _net(cause: BaseException | None) -> TelegramNetworkError:
    e = TelegramNetworkError(method=GetMe(), message="network")
    e._cause = cause                                             # type: ignore[attr-defined] — см. _Api
    return e


@pytest.fixture
async def bot():
    """Бот на сессии бота; сессия закрывается после теста — без «Unclosed client session»."""
    out = Bot(TOKEN, session=tg_session.make())
    try:
        yield out
    finally:
        await out.session.close()


async def test_a_connect_timeout_is_retried_three_times_with_a_short_connect_limit(monkeypatch, bot):
    api = _Api(monkeypatch, *(_net(aiohttp.ServerTimeoutError("connect")) for _ in range(3)))
    with pytest.raises(TelegramNetworkError):
        await bot(GetMe())
    assert api.calls == 3, "неудачное соединение не повторилось положенные три раза"
    for tmo in api.timeouts:
        assert isinstance(tmo, aiohttp.ClientTimeout)
        assert tmo.sock_connect == timeouts.OUT_CONNECT == 5.0
        assert tmo.total == timeouts.OUT_TOTAL == 10.0


async def test_a_refused_route_is_retried_and_the_second_attempt_returns_the_answer(monkeypatch, bot):
    api = _Api(monkeypatch, _net(connect_refused()), {"id": 1, "is_bot": True, "first_name": "b"})
    assert await bot(GetMe()) == {"id": 1, "is_bot": True, "first_name": "b"}
    assert api.calls == 2, "после удачной попытки сессия продолжила пробовать"


async def test_a_timeout_of_a_sent_request_is_not_retried(monkeypatch, bot):
    api = _Api(monkeypatch, _net(asyncio.TimeoutError()), {"id": 1})
    with pytest.raises(TelegramNetworkError):
        await bot(GetMe())
    assert api.calls == 1, "таймаут уже отправленного запроса повторился"


async def test_an_api_error_is_not_retried(monkeypatch, bot):
    api = _Api(monkeypatch, TelegramBadRequest(method=GetMe(), message="Bad Request: chat not found"), {"id": 1})
    with pytest.raises(TelegramBadRequest):
        await bot(GetMe())
    assert api.calls == 1, "ошибка Bot API повторилась как сетевая"


async def test_a_network_error_without_a_cause_is_not_retried(monkeypatch, bot):
    api = _Api(monkeypatch, _net(None), {"id": 1})
    with pytest.raises(TelegramNetworkError):
        await bot(GetMe())
    assert api.calls == 1


def test_the_session_is_always_pinned_to_ipv4():
    assert tg_session.make()._connector_init["family"] == socket.AF_INET               # noqa: SLF001
    assert tg_session.RetryingSession()._connector_init["family"] == socket.AF_INET    # noqa: SLF001


def test_the_default_total_limit_is_ten_seconds():
    assert tg_session.TOTAL_S == 10.0
    assert tg_session.make().timeout == 10.0, "сессия не взяла TOTAL_S общим пределом запроса"


async def test_an_explicit_timeout_becomes_the_total_limit(monkeypatch, bot):
    """Явный таймаут вызова (длинный опрос `getUpdates`) — общий предел запроса вместо `TOTAL_S`, соединение
    при этом остаётся коротким."""
    api = _Api(monkeypatch, {"id": 1})
    await bot(GetMe(), request_timeout=60)
    assert api.timeouts[0].total == 60.0
    assert api.timeouts[0].sock_connect == 5.0


async def test_the_test_suite_network_guard_still_closes_the_subclass(monkeypatch, bot):
    """Сторож сети тестов срабатывает и через наследника `AiohttpSession`: ни один тест не ходит в Telegram."""
    monkeypatch.setattr(tg_session, "RETRY_PAUSE_S", 0)
    guard = sys.modules["tests5.conftest"]
    with pytest.raises(TelegramNetworkError):
        await bot(GetMe())
    tried = list(guard._attempts)                                # noqa: SLF001 — сторож ведёт свой список
    guard._attempts.clear()                                      # noqa: SLF001 — попытка здесь — и есть проверка
    assert tried and all("api.telegram.org" in t for t in tried)
