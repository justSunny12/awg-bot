"""Словарь роли установки: перевод данных кнопок разделов.

Свойства: данные кнопок разделов сервера из эталонов 4.2.0 (снимок `fixtures/callbacks-420.txt`)
разбираются и упаковываются обратно байт в байт; чужой префикс — `None`; роль — по слову привета.

Цена ошибки: кнопка настроек, оставшаяся в чате от прежней сборки, ведёт не в тот раздел или
падает в «устаревшую».
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.bot import roles
from awgbot.bot.callbacks import Menu

FIXTURE = Path(__file__).parent / "fixtures" / "callbacks-420.txt"
MAIN = roles.MAIN.cb


def _lines(prefix: str) -> list[str]:
    return [s for s in FIXTURE.read_text(encoding="utf-8").splitlines()
            if s.startswith(prefix) and not s.startswith("#")]


def test_server_buttons_of_the_release_parse_and_pack_back():
    lines = _lines("set:")
    assert len(lines) >= 20, "снимок без данных кнопок разделов сервера"
    for s in lines:
        got = MAIN.parse(s)
        assert got is not None and MAIN.pack(*got).pack() == s, s


@pytest.mark.parametrize("cb, data", [(MAIN, "gw:panel:"), (MAIN, "m:main"), (MAIN, None), (MAIN, "")])
def test_foreign_prefix_is_none(cb, data):
    assert cb.parse(data) is None


def test_menu_is_the_role_main():
    assert MAIN.menu() == Menu(action="main")


def test_role_by_hello_word():
    assert roles.of("server") is roles.MAIN
    assert roles.of("gateway") is None
    assert roles.of("client") is None and roles.of("") is None


async def test_a_gateway_greeting_refuses_bot_start(monkeypatch):
    import asyncio
    from unittest.mock import Mock
    from awgbot.bot.agent import Link
    from awgbot.bot.main import _start

    peer = Mock()
    from awgbot.bot.api import UiPort
    link = Link(UiPort(asyncio.get_running_loop(), db=Mock(), bot=None))
    async def attempt():
        return peer, asyncio.create_task(asyncio.sleep(0)), "gateway"
    monkeypatch.setattr(link, "_attempt", attempt)
    try:
        assert await _start(link) == ""
        peer.shut.assert_called_once()
    finally:
        await link.close()
