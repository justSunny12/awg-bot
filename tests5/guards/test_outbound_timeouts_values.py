"""Точечно: значения пределов запросов наружу — константы модулей и умолчания сигнатур.

Сторож обхода (`test_outbound_timeouts.py`) видит число только там, где оно выводится из
исходника; предел, взятый из настроек или чужого модуля, сверяется здесь значением.
Цена ошибки: проверка обновлений, пул адресов Telegram или почта держат такт дольше правила.
"""
from __future__ import annotations

import inspect

import pytest

from tests5.guards.test_outbound_timeouts import LIMIT, REPO, _py_hits

pytestmark = pytest.mark.unit


def test_the_module_constants_for_outbound_requests_are_ten_seconds():
    """GitHub, пул адресов Telegram, почта и IPv4-опенер — по 10 с, соединение — 5 с: иначе
    проверка обновлений или опрос ящика держит такт дольше правила."""
    from awgbot.agent.channels.telegram import _net as tgnet
    from awgbot.agent.notify.mail import _net as mailnet
    from awgbot.agent.updates import _net as github
    from awgbot.common import net4
    assert github.TIMEOUT_S == LIMIT, "запрос к GitHub дольше 10 с"
    assert tgnet.FETCH_TIMEOUT == LIMIT, "скачивание пула адресов дольше 10 с"
    assert mailnet.TIMEOUT_S == LIMIT, "запрос к почтовому серверу дольше 10 с"
    assert net4.TIMEOUT_S == LIMIT and net4.CONNECT_S <= 5, "IPv4-опенер дольше правила"


def test_the_lists_fetch_limit_from_the_settings_is_ten_seconds():
    """Скачивание списков берёт предел из своей модели (`LISTS_FETCH_S`): обход его числа не
    видит — значение сверяется здесь."""
    from awgbot.agent.routing.model import LISTS_FETCH_S
    assert 0 < float(LISTS_FETCH_S) <= LIMIT


def test_the_default_timeouts_of_the_wrappers_are_ten_seconds():
    """Умолчания почтовых соединений и IPv4-опенера — 10 с: вызывающий без явного timeout
    получает предел правила."""
    from awgbot.agent.notify.mail import _net as mailnet
    from awgbot.common import net4
    for fn in (mailnet.smtp_open, mailnet.imap_open, net4.urlopen):
        assert inspect.signature(fn).parameters["timeout"].default == LIMIT, f"{fn.__name__}: умолчание не 10 с"
    assert inspect.signature(net4.connect4).parameters["timeout"].default == LIMIT


def test_the_installer_pairing_asks_telegram_within_ten_seconds():
    """Опознание администратора кодом при установке: deleteWebhook, getMe, ответ в
    чат и подтверждение апдейта — по умолчанию api(), 10 с (было 35: при
    вялом аплинке установщик висел на каждом запросе по полминуты); дольше —
    только длинный опрос, явным пределом."""
    from tools import pair
    assert pair.TIMEOUT == 10
    assert inspect.signature(pair.api).parameters["timeout"].default == pair.TIMEOUT
    long_poll = _py_hits(REPO / "tools" / "pair.py", "tools/pair.py")
    assert [(h[2], h[5]) for h in long_poll] == [('resp = api(token, "getUpdates",', pair.POLL_TIMEOUT + 10)], long_poll
