"""Очередь неушедших слов канала пары (runtime/pairlink `_outbox`) — о паре: остановка канала и
смена роли (пара снята, новое сопряжение) её чистят, первая сессия следующей пары слов прежней не
получает. Пока роль та же — очередь ждёт следующей сессии, как прежде.

Цена ошибки: новой стороне — `down`, `taken` или взгляд голосующего о прошлой паре в первые две
минуты её первой сессии.
"""
from __future__ import annotations

import types

import pytest

from awgbot.runtime import pairlink

pytestmark = pytest.mark.unit


class _Server:
    """Сторона слушателя без сокета: сессии нет, остановка помнится."""

    def __init__(self) -> None:
        self.online = False
        self.stopped = False

    async def ensure(self) -> None:
        return None

    async def send(self, kind, body=None) -> bool:
        return False

    async def stop(self) -> None:
        self.stopped = True


def _svc(role: str):
    return types.SimpleNamespace(reserve_link_role=lambda: role)


async def test_stopping_the_channel_drops_the_words_of_the_pair(monkeypatch):
    monkeypatch.setattr(pairlink, "_link", _Server())
    assert await pairlink.send("qview", {"l": "a", "w": "uns"}) is False
    assert "qview" in pairlink._outbox, "подготовка: слово не легло в очередь"
    await pairlink.shutdown()
    assert pairlink._outbox == {}, "слова снятой пары ждут следующей сессии"


async def test_a_role_change_drops_the_words_of_the_pair(monkeypatch):
    old = _Server()
    monkeypatch.setattr(pairlink, "_link", old)
    await pairlink.send("down", {"reason": "DUMMY"})
    await pairlink.ensure(_svc(""))                      # пары больше нет
    assert old.stopped and pairlink._link is None
    assert pairlink._outbox == {}, "слова прежней пары пережили снятие роли"


async def test_the_same_role_keeps_the_words_for_the_next_session(monkeypatch):
    link = _Server()
    monkeypatch.setattr(pairlink, "_link", link)
    await pairlink.send("taken", {})
    await pairlink.ensure(_svc("inviter"))               # такт: роль та же
    assert pairlink._link is link and "taken" in pairlink._outbox, "очередь снята без смены роли"
