"""Журнал процесса бота (`bot/main.py` `_journal`): форматтер скрывает секрет токена во всей строке, с
трассировкой, — и в строках aiogram, который пишет адрес запроса с токеном в причину сетевой ошибки.

Цена ошибки: токен в journald — у любого, кто читает журнал хоста, полный доступ к боту.
"""
from __future__ import annotations

import io
import logging

import pytest

from awgbot.bot import main as bot_main
from awgbot.common import log as reqlog

TOKEN = "123456:" + "DUMMY" * 7


def test_the_journal_handler_redacts(monkeypatch: pytest.MonkeyPatch) -> None:
    got: dict[str, object] = {}
    monkeypatch.setattr(logging, "basicConfig", lambda **kw: got.update(kw))
    handler = bot_main._journal(io.StringIO())
    assert got["handlers"] == [handler]
    assert isinstance(handler.formatter, reqlog.RedactingFormatter)


def test_an_aiogram_line_with_a_traceback_shows_no_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logging, "basicConfig", lambda **kw: None)
    out = io.StringIO()
    handler = bot_main._journal(out)
    logger = logging.getLogger("aiogram.dispatcher")
    logger.addHandler(handler)
    try:
        try:
            raise RuntimeError(f"Cannot connect to host https://api.telegram.org/bot{TOKEN}/getUpdates")
        except RuntimeError:
            logger.error("Failed to fetch updates - %s", f"https://api.telegram.org/bot{TOKEN}/getUpdates",
                         exc_info=True)
    finally:
        logger.removeHandler(handler)
    text = out.getvalue()
    assert "Traceback" in text and "getUpdates" in text
    assert "DUMMY" not in text and text.count(reqlog.HIDDEN) >= 2


def test_a_five_digit_bot_id_is_a_token_too() -> None:
    assert reqlog.redact("12345:" + "DUMMY" * 5) == f"12345:{reqlog.HIDDEN}"
    assert reqlog.redact("bot12345:" + "DUMMY" * 5 + "/getMe") == f"bot12345:{reqlog.HIDDEN}/getMe"
