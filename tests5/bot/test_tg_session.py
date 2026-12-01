"""Сессия Bot API бота (`bot/tg/session.py`): короткий таймаут соединения и повтор неудачного connect.

Цена ошибки: без короткого connect каждое зависшее соединение с Telegram держит кнопку или уведомление минуту;
повтор не того класса ошибок — дважды отправленное сообщение (запрос уже ушёл) или проглоченная ошибка Bot API;
повтор, который ищет причину не там, где её держит aiogram, — молча не повторяет ничего; сессия без AF_INET на
шлюзе — попытка по v6 в никуда через v4-туннель.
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
    """Подмена базового `make_request`: очередь исходов по попыткам. Исход — исключение (поднимается
    `from None`, причина — в `original`, как это делает aiogram) или значение. Копит переданные таймауты."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.timeouts: list[Any] = []
        api = self

        async def _make_request(session: Any, bot: Any, method: Any, timeout: Any = None) -> Any:
            api.timeouts.append(timeout)
            out = api.outcomes.pop(0)
            if isinstance(out, BaseException):
                raise out from None
            return out

        monkeypatch.setattr(AiohttpSession, "make_request", _make_request)
        monkeypatch.setattr(tg_session, "RETRY_PAUSE_S", 0)

    @property
    def calls(self) -> int:
        return len(self.timeouts)


def _net(cause: BaseException | None) -> TelegramNetworkError:
    e = TelegramNetworkError(method=GetMe(), message="network")
    if cause is not None:
        e.original = cause
    return e


@pytest.fixture
async def bot():
    """Бот на сессии бота; сессия закрывается после теста — без «Unclosed client session»."""
    out = Bot(TOKEN, session=tg_session.make())
    try:
        yield out
    finally:
        await out.session.close()


# ── предел соединения — у коннектора ────────────────────────────────────

async def test_the_session_builds_the_short_connector_pinned_to_ipv4():
    session = tg_session.make()
    try:
        assert session._connector_type is tg_session._ShortConnect                       # noqa: SLF001
        client = await session.create_session()
        conn = client.connector
        assert isinstance(conn, tg_session._ShortConnect)                                # noqa: SLF001
        assert conn.connect_s == tg_session.CONNECT_S == timeouts.OUT_CONNECT == 5.0
        assert conn._family == socket.AF_INET                                            # noqa: SLF001
    finally:
        await session.close()


@pytest.mark.parametrize("request_tmo", [aiohttp.ClientTimeout(total=10.0),
                                         aiohttp.ClientTimeout(total=60.0, sock_read=3.0)],
                         ids=["total-limit", "long-poll"])
async def test_the_connector_shortens_only_the_connect_limit_of_any_request(monkeypatch, request_tmo):
    """aiogram собирает на запрос `ClientTimeout(total=…)` без предела соединения; коннектор добавляет его,
    остальное не трогает. Настоящий `connect` коннектора, базовый — записью аргумента (в сеть не ходим)."""
    seen: list[aiohttp.ClientTimeout] = []

    async def _base_connect(self: Any, req: Any, traces: Any, timeout: aiohttp.ClientTimeout) -> str:
        seen.append(timeout)
        return "conn"

    monkeypatch.setattr(aiohttp.TCPConnector, "connect", _base_connect)
    conn = tg_session._ShortConnect(connect_s=tg_session.CONNECT_S)                      # noqa: SLF001
    try:
        assert await conn.connect(None, [], request_tmo) == "conn"                       # type: ignore[arg-type]
    finally:
        await conn.close()
    assert len(seen) == 1
    assert seen[0].sock_connect == conn.connect_s == 5.0
    assert (seen[0].total, seen[0].sock_read, seen[0].connect, seen[0].ceil_threshold) == \
        (request_tmo.total, request_tmo.sock_read, request_tmo.connect, request_tmo.ceil_threshold)


async def test_without_an_explicit_timeout_the_base_request_takes_the_session_limit(monkeypatch, bot):
    api = _Api(monkeypatch, {"id": 1})
    await bot(GetMe())
    assert api.timeouts in ([None], [tg_session.TOTAL_S]), "в aiogram ушёл не срок запроса числом"


async def test_an_explicit_timeout_goes_to_the_base_request_as_a_number(monkeypatch, bot):
    """Явный таймаут вызова (длинный опрос `getUpdates`) — общий предел запроса вместо `TOTAL_S`; aiogram сам
    оборачивает его в `ClientTimeout`, готовый объект он не принимает."""
    api = _Api(monkeypatch, {"id": 1})
    await bot(GetMe(), request_timeout=60)
    assert api.timeouts == [60]


def test_the_session_is_always_pinned_to_ipv4():
    assert tg_session.make()._connector_init["family"] == socket.AF_INET               # noqa: SLF001
    assert tg_session.RetryingSession()._connector_init["family"] == socket.AF_INET    # noqa: SLF001


def test_the_default_total_limit_is_ten_seconds():
    assert tg_session.TOTAL_S == 10.0
    assert tg_session.make().timeout == 10.0, "сессия не взяла TOTAL_S общим пределом запроса"


# ── повтор — только неудачи соединения ──────────────────────────────────

@pytest.mark.parametrize("cause", [lambda: aiohttp.ConnectionTimeoutError("connect"), connect_refused],
                         ids=["connect-timeout", "refused-route"])
async def test_a_failed_connect_is_retried_up_to_the_limit_and_the_last_error_is_raised(monkeypatch, bot, cause):
    errors = [_net(cause()) for _ in range(tg_session.ATTEMPTS)]
    api = _Api(monkeypatch, *errors)
    with pytest.raises(TelegramNetworkError) as got:
        await bot(GetMe())
    assert api.calls == tg_session.ATTEMPTS == 3, "неудачное соединение не повторилось положенные три раза"
    assert got.value is errors[-1]


async def test_a_refused_route_is_retried_and_the_second_attempt_returns_the_answer(monkeypatch, bot):
    api = _Api(monkeypatch, _net(connect_refused()), {"id": 1, "is_bot": True, "first_name": "b"})
    assert await bot(GetMe()) == {"id": 1, "is_bot": True, "first_name": "b"}
    assert api.calls == 2, "после удачной попытки сессия продолжила пробовать"


async def test_a_timeout_of_a_sent_request_is_not_retried(monkeypatch, bot):
    api = _Api(monkeypatch, _net(asyncio.TimeoutError()), {"id": 1})
    with pytest.raises(TelegramNetworkError):
        await bot(GetMe())
    assert api.calls == 1, "таймаут уже отправленного запроса повторился"


async def test_a_read_timeout_of_a_sent_request_is_raised_from_the_first_attempt(monkeypatch, bot):
    first = _net(aiohttp.SocketTimeoutError("read"))
    api = _Api(monkeypatch, first, {"id": 1})
    with pytest.raises(TelegramNetworkError) as got:
        await bot(GetMe())
    assert api.calls == 1, "таймаут чтения отправленного запроса повторился"
    assert got.value is first


async def test_an_api_error_is_not_retried(monkeypatch, bot):
    api = _Api(monkeypatch, TelegramBadRequest(method=GetMe(), message="Bad Request: chat not found"), {"id": 1})
    with pytest.raises(TelegramBadRequest):
        await bot(GetMe())
    assert api.calls == 1, "ошибка Bot API повторилась как сетевая"


async def test_a_network_error_without_an_original_is_not_retried(monkeypatch, bot):
    api = _Api(monkeypatch, _net(None), {"id": 1})
    with pytest.raises(TelegramNetworkError):
        await bot(GetMe())
    assert api.calls == 1


async def test_the_test_suite_network_guard_still_closes_the_subclass(monkeypatch, bot):
    """Сторож сети тестов срабатывает и через наследника `AiohttpSession` с наследником коннектора: ни один тест
    не ходит в Telegram, а запрос доходит до установления соединения."""
    monkeypatch.setattr(tg_session, "RETRY_PAUSE_S", 0)
    guard = sys.modules["tests5.conftest"]
    with pytest.raises(TelegramNetworkError):
        await bot(GetMe())
    tried = list(guard._attempts)                                # noqa: SLF001 — сторож ведёт свой список
    guard._attempts.clear()                                      # noqa: SLF001 — попытка здесь — и есть проверка
    assert tried and all("api.telegram.org" in t for t in tried)
