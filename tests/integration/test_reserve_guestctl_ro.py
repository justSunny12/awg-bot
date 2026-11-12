"""Слово «только читаю» по локальному каналу бот резерва ↔ гость (runtime/pairlink/guestctl.py) на
настоящем unix-сокете: `jro{e, at}` — на каждый hello и по смене на такте канала; `takeover{rearm}` —
гостю как есть, его ответ `jro{e: 0}` — боту резерва без повтора тактом.

Цена ошибки: факт, не повторённый на hello, — после перезапуска бота резерва кнопки нет, хотя гость
только читает (или есть, хотя он снова пишет); уступка по пробе кворума, не замеченная тактом, —
администратор резерва о ней не узнаёт; признак `rearm`, потерянный в канале, — кнопка без
действия; сбой сборки слова, рвущий канал, — гость без связи с ботом резерва.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import types

import pytest

from awgbot.runtime.pairlink import guestctl
from tests.integration.test_reserve_guestctl import _GuestSvc, _ResSvc, _until

pytestmark = pytest.mark.integration


class _Res(_ResSvc):
    def __init__(self):
        super().__init__()
        self.ro: list[dict] = []

    def reserve_guest_ro_in(self, body):
        self.ro.append(dict(body))


class _Guest(_GuestSvc):
    def __init__(self):
        super().__init__()
        self.mark = {"e": 0}
        self.words: list[tuple[str, dict]] = []

    def guest_jrn_ro(self):
        if isinstance(self.mark, Exception):
            raise self.mark
        return dict(self.mark)

    def guest_jrn_in(self, kind, body):
        self.words.append((kind, dict(body)))
        if kind == "takeover" and body.get("rearm") is True:
            self.mark = {"e": 0}
            return [("jro", {"e": 0})]
        return []


@pytest.fixture()
async def pair():
    d = tempfile.mkdtemp(prefix="rg", dir="/tmp")
    path = os.path.join(d, "g.sock")
    res, gst = _Res(), _Guest()
    gst.mark = {"e": 5, "at": "2026-10-21T03:12:00+05:00"}
    server = guestctl.GuestCtlServer(res, path)
    client = guestctl.GuestCtlClient(gst, path)
    await server.ensure()
    client.start()
    yield types.SimpleNamespace(server=server, client=client, res=res, guest=gst, path=path)
    await client.stop()
    await server.stop()
    shutil.rmtree(d, ignore_errors=True)


async def test_the_guest_tells_on_hello_that_it_only_reads(pair):
    assert await _until(lambda: pair.res.ro), "hello без слова jro"
    assert pair.res.ro[0] == {"e": 5, "at": "2026-10-21T03:12:00+05:00"}


async def test_the_word_is_repeated_on_every_hello_even_when_unchanged(pair):
    await _until(lambda: pair.res.ro)
    await pair.server.stop()
    fresh = guestctl.GuestCtlServer(pair.res, pair.path)
    await fresh.ensure()
    try:
        assert await _until(lambda: len(pair.res.ro) >= 2, 15), "после перезапуска бота резерва слово не повторено"
        assert pair.res.ro[-1]["e"] == 5
    finally:
        await fresh.stop()
    pair.server = fresh


async def test_a_change_goes_on_the_channel_tick_and_the_same_value_does_not(pair):
    await _until(lambda: pair.res.ro)
    n = len(pair.res.ro)
    for _ in range(3):
        assert await pair.client.send_online() is True
    await _until(lambda: pair.server.online_count == 3)
    assert len(pair.res.ro) == n, "то же значение переслано на такте"
    pair.guest.mark = {"e": 6, "at": "2026-10-21T04:00:00+05:00"}   # уступка по пробе — мимо канала
    assert await pair.client.send_online() is True
    assert await _until(lambda: len(pair.res.ro) == n + 1), "смена не ушла на такте"
    assert pair.res.ro[-1]["e"] == 6


async def test_rearm_reaches_the_guest_as_is_and_its_answer_is_not_repeated_by_the_tick(pair):
    await _until(lambda: pair.res.ro)
    assert await pair.server.send("takeover", {"rearm": True}) is True
    assert await _until(lambda: pair.guest.words), "слово до гостя не дошло"
    kind, body = pair.guest.words[0]
    assert kind == "takeover" and body.get("rearm") is True, pair.guest.words
    assert await _until(lambda: pair.res.ro[-1] == {"e": 0, "at": None}), pair.res.ro
    n = len(pair.res.ro)
    assert await pair.client.send_online() is True
    await _until(lambda: pair.server.online_count == 3)
    assert len(pair.res.ro) == n, "ответ на rearm повторён тактом"


async def test_a_failing_word_does_not_break_the_channel(pair):
    await _until(lambda: pair.res.ro)
    pair.guest.mark = RuntimeError("замок базы")
    pair.guest.online = 9
    assert await pair.client.send_online() is True
    assert await _until(lambda: pair.server.online_count == 9)
    assert pair.server.connected() and pair.client.connected()
