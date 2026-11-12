"""Передача резервной копии серверу во время сопряжения стоящего шлюза.

В сессии сопряжения наружу уходят только слова подключения (`JOIN_WORDS`): сервер
на связь шлюз ещё не пустил. Передача копии в это время отвечает той же причиной,
что без связи с сервером (`offline`), а не «связь оборвалась» (`broken`): связи
ничего не сделалось. Части не отправляются, возможности сервера не спрашиваются;
после сопряжения передача идёт как обычно.

Отправка — настоящая (`outbox._send` с признаком сопряжения), сокета нет.

Цена ошибки: «связь оборвалась — пришли файл снова» посреди подключения шлюза —
человек шлёт файл раз за разом, а он не уйдёт, пока не введён код.
"""
from __future__ import annotations

import asyncio

import pytest

from awgbot.bot import texts
from awgbot.runtime import linkserver
from tests.integration.test_gateway_relay import SERVER_BOT, _Agent, _blob

pytestmark = pytest.mark.integration


@pytest.fixture()
def taken(monkeypatch) -> list:
    """Приём копии сервером: что дошло до его рельсов восстановления."""
    got: list = []

    async def on_restore(slot, blob, name):
        got.append((slot, blob, name))
        return ""
    monkeypatch.setattr(linkserver, "_on_restore", on_restore)
    return got


def test_during_pairing_the_transfer_is_offline_and_nothing_is_sent(tmp_path, taken):
    a = _Agent(tmp_path)
    del a.c._send                                       # настоящая отправка с её проверкой сопряжения
    asked: list[int] = []
    real_caps = a.s.link_server_caps
    a.s.link_server_caps = lambda: asked.append(1) or real_caps()
    a.c._pairing = True
    res = asyncio.run(a.c.send_backup(_blob(), "b.tgz.enc"))
    assert res == {"ok": False, "why": "offline", "error": ""}, res
    assert a.c._seq == 0 and asked == [], "в сессии сопряжения что-то ушло или спрашивались возможности сервера"
    assert texts.gw_relay_result(res, SERVER_BOT) != texts.gw_relay_result(
        {"ok": False, "why": "broken"}, SERVER_BOT), "в чате — «связь оборвалась»"
    assert taken == []
    a.db.close()


def test_after_pairing_the_transfer_goes_as_usual(tmp_path, taken):
    got = taken
    a = _Agent(tmp_path)
    a.c._pairing = True
    assert asyncio.run(a.c.send_backup(_blob(), "b.tgz.enc"))["why"] == "offline"
    a.c._pairing = False
    assert asyncio.run(a.c.send_backup(_blob(), "b.tgz.enc"))["ok"] and len(got) == 1
    a.db.close()
