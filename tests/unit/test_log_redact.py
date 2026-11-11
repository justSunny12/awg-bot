"""Журнал не выпускает секреты: токен Bot API и путь вебхука.

Токен бота стоит в адресе каждого запроса Bot API, а адрес — в тексте сетевой
ошибки: «Connection timeout to host https://api.telegram.org/bot<токен>/getUpdates».
Причину ошибки пишут в журнал десятки мест; токен скрывает форматтер — во всей
готовой строке, с трассировкой. Путь чужого вебхука — его секрет: в журнал
идёт адрес без пути.

Цена ошибки: id бота и полтора десятка знаков секретной части токена в журнале
службы (его читает любой с доступом к journald и присылают в сообщениях о сбое).
"""
from __future__ import annotations

import logging

import pytest

from awgbot.common.log import HIDDEN, RedactingFormatter, redact, url_origin
from awgbot.runtime.main import common

pytestmark = pytest.mark.unit

TOKEN = "1234567890:AAF-xK3_dummyDUMMYdummyDUMMYdummy12"
URL = f"https://api.telegram.org/bot{TOKEN}/getUpdates"


@pytest.mark.parametrize("text, want", [
    (f"Connection timeout to host {URL}", f"Connection timeout to host https://api.telegram.org/bot1234567890:{HIDDEN}/getUpdates"),
    (f"токен {TOKEN} в строке", f"токен 1234567890:{HIDDEN} в строке"),
    (f"обрезано: https://api.telegram.org/bot{TOKEN[:24]}", f"обрезано: https://api.telegram.org/bot1234567890:{HIDDEN}"),
    (f"{URL} и ещё {URL}", f"https://api.telegram.org/bot1234567890:{HIDDEN}/getUpdates и ещё "
                           f"https://api.telegram.org/bot1234567890:{HIDDEN}/getUpdates"),
])
def test_the_secret_part_of_a_bot_token_is_hidden(text, want):
    assert redact(text) == want
    assert TOKEN.split(":")[1][:6] not in redact(text)


@pytest.mark.parametrize("text", [
    "2026-11-11T20:40:11+05:00 INFO awgbot.main: старт", "telegram:123456789", "apikey:k7f2aa01",
    "10.8.1.2:51820", "[fd00::1]:443", "порт 51820: занят", "req=b17>a52", "sha256 4c1f…:9", "версия 4.9.0: ок",
    "203.0.113.12:80/путь", "эпоха 1234567: принята",
])
def test_ordinary_text_is_left_alone(text):
    assert redact(text) == text


def _line(formatter: logging.Formatter, msg: str, *args: object, exc: BaseException | None = None) -> str:
    info = (type(exc), exc, exc.__traceback__) if exc is not None else None
    return formatter.format(logging.LogRecord("awgbot.tg", logging.WARNING, __file__, 1, msg, args, info))


@pytest.mark.parametrize("journald", [True, False])
def test_the_log_formatter_of_the_service_hides_the_token_in_message_arguments_and_traceback(journald, monkeypatch):
    monkeypatch.setattr(common, "under_journald", lambda env=None, fd=2: journald)
    formatter = common.log_formatter()
    assert isinstance(formatter, RedactingFormatter)
    try:
        raise OSError(f"Cannot connect to host {URL}")
    except OSError as e:
        line = _line(formatter, "Bot API: соединение не установилось (%s: %s)", type(e).__name__, str(e)[:80], exc=e)
    assert "AAF-xK" not in line and "1234567890:" + HIDDEN in line
    assert "Traceback" in line, "трассировка на месте — скрыт только токен"


def test_the_exit_line_about_telegram_hides_the_token():
    class TelegramNetworkError(Exception):
        pass
    TelegramNetworkError.__module__ = "aiogram.exceptions"
    line = common.exit_line(TelegramNetworkError(f"HTTP Client says - ServerDisconnectedError: {URL}"))
    assert line is not None and "AAF-xK" not in line and HIDDEN in line


@pytest.mark.parametrize("url, want", [
    ("https://203.0.113.12:80/f2L7b6Aer_secret-path", "https://203.0.113.12:80"),
    ("https://vpn.example.org/hook/abc?x=1", "https://vpn.example.org"),
    ("https://vpn.example.org", "https://vpn.example.org"),
    ("", ""), (None, ""),
])
def test_a_foreign_webhook_address_goes_to_the_log_without_its_path(url, want):
    assert url_origin(url) == want
