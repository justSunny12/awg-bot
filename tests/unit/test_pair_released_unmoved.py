"""Поле `unmoved` слова `released` на проводах (runtime/pairlink/guestctl.py — локальный канал гостя с
ботом резерва; runtime/pairlink/__init__.py: `send_released`; runtime/pairlink/inbound.py: `_in_released`).

Гость называет число непереданных записей своего хвоста из открытия в слове о сдаче права записи; бот
резерва передаёт его основе в слове `released` канала пары, основа — своему разбору как есть (форму
судит приём). Без числа слова — прежние.

Цена ошибки: число теряется по дороге — итог возврата молчит о пропавших правках; поле не того вида рвёт
сессию пары посреди возврата.
"""
from __future__ import annotations

import pytest

from awgbot.common import pairid1
from awgbot.runtime import pairlink
from awgbot.runtime.pairlink import common as plc
from awgbot.runtime.pairlink import guestctl
from awgbot.runtime.pairlink.server import PairServer

pytestmark = pytest.mark.unit

KEY = b"k" * 32
NEW = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR) + [pairid1.CAP]


class _Writer:
    def __init__(self):
        self.lines: list[bytes] = []

    def write(self, line: bytes) -> None:
        self.lines.append(line)

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        pass

    async def wait_closed(self) -> None:
        pass


class _Svc:
    """Основа в возврате: что дошло до разбора `released`."""

    def __init__(self):
        self.got: list[tuple] = []

    def reserve_out(self):
        return "returning"

    def reserve_released_jrn_in(self, *args):
        self.got.append(args)
        return []


def _session() -> plc._Session:
    sess = plc._Session(_Writer(), KEY, listener=True)
    sess.hello = True
    sess.ready.set()
    plc.caps_in(sess, NEW)
    return sess


async def test_the_reserve_takes_the_number_from_the_guest_word(tmp_path):
    srv = guestctl.GuestCtlServer(object(), str(tmp_path / "g.sock"))
    await srv._handle({"kind": "released", "line": "DUMMY", "epoch": 4, "last": 9, "unmoved": 3})
    await srv._handle({"kind": "released", "line": "DUMMY", "epoch": 4, "last": 9})
    (k1, b1), (k2, b2) = srv.take_words()
    assert (k1, k2) == ("released_jrn", "released_jrn")
    assert b1 == {"line": "DUMMY", "epoch": 4, "last": 9, "unmoved": 3}, b1
    assert {k: v for k, v in b2.items() if v is not None} == {"line": "DUMMY", "epoch": 4, "last": 9}, b2


async def test_send_released_carries_the_number_only_when_named(monkeypatch):
    got: list[tuple] = []

    async def send(kind, body=None):
        got.append((kind, dict(body)))
        return True
    monkeypatch.setattr(pairlink, "send", send)
    assert await pairlink.send_released({"gen": 7, "blob": "", "epoch": 4, "last": 9, "unmoved": 3}) is True
    assert await pairlink.send_released({"gen": 7, "blob": "", "epoch": 4, "last": 9}) is True
    assert got == [("released", {"gen": 7, "i": 0, "n": 1, "blob": "", "epoch": 4, "last": 9, "unmoved": 3}),
                   ("released", {"gen": 7, "i": 0, "n": 1, "blob": "", "epoch": 4, "last": 9})], got


@pytest.mark.parametrize("value", [3, "3", 3.5, None, [3], {"n": 3}, -1, True])
async def test_the_primary_passes_the_field_as_is_and_the_session_holds(value):
    svc = _Svc()
    srv = PairServer(svc)
    ok = await srv._handle_safe(_session(), {"t": "released", "gen": 7, "i": 0, "n": 1, "blob": "", "epoch": 4,
                                             "last": 9, "unmoved": value})
    assert ok, "поле не того вида порвало сессию"
    assert svc.got == [(4, 9, value)], svc.got


async def test_without_the_field_the_primary_gets_none():
    svc = _Svc()
    srv = PairServer(svc)
    assert await srv._handle_safe(_session(), {"t": "released", "gen": 7, "i": 0, "n": 1, "blob": "", "epoch": 4,
                                               "last": 9})
    assert svc.got == [(4, 9, None)], svc.got


class _Home:
    """Основа дома (после сорванного переезда) — или резерв с гостем: куда ушло слово."""

    def __init__(self):
        self.home: list[tuple] = []
        self.stored: list[tuple] = []

    def reserve_out(self):
        return "home"

    def reserve_released_jrn_in(self, *args):
        self.home.append(args)
        return []

    def reserve_released_jrn_store(self, *args):
        self.stored.append(args)
        return []


async def test_at_home_the_word_with_the_number_goes_to_the_primary_and_without_it_to_the_guest_store():
    """Число непереданного хвоста гостя — основе и дома (её `back` остановил живого гостя): в отметку
    своего ожидания, а не гостю этого сервера; слово без числа вне возврата идёт, как прежде."""
    svc = _Home()
    srv = PairServer(svc)
    word = {"t": "released", "gen": 7, "i": 0, "n": 1, "blob": "", "epoch": 4, "last": 9}
    assert await srv._handle_safe(_session(), {**word, "unmoved": 3})
    assert await srv._handle_safe(_session(), word)
    assert (svc.home, svc.stored) == ([(4, 9, 3)], [(4, 9)])
