"""Общее всем стендам бота: темп чата не спит по-настоящему, кодеки договоров — одни на процесс, а экран,
не собравшийся из-за недостающего имени, роняет тест.

Темп. Стенды отдают свой `Pace` циклу событий, а обработчики берут темп бота сами (`tg/pace.of`) — и каждый второй показ
в том же чате ждал бы настоящую секунду. Сам темп проверяют `test_tg_pace.py` и `test_tg_send.py` — своими часами и сном.

Кодеки. Агент и заглушки стенда строили бы кодек каждого метода договора заново в каждом тесте (`tests5/kit/codecs.py`).

Экран. Реестр (`bot/screens.render`) отказ сборщика глушит строкой журнала: человек видит главную вместо раздела, а тест,
который на текст не смотрит, — ничего. Тесту, который ломает сборщик нарочно, — метка `broken_screen`.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest

from awgbot.bot.tg import pace
from tests5.kit import codecs

_SCREENS = "awgbot.bot.screens"


async def _at_once(_seconds: float) -> None:
    await asyncio.sleep(0)


class _Quick(pace.Pace):
    def __init__(self, *, sleep: Callable[[float], Awaitable[Any]] | None = None, **kw: Any) -> None:
        super().__init__(sleep=sleep or _at_once, **kw)


@pytest.fixture(autouse=True)
def _pace_without_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pace, "Pace", _Quick)              # `of` заводит темп бота по этому имени


@pytest.fixture(autouse=True)
def _contract_codecs_once(monkeypatch: pytest.MonkeyPatch) -> None:
    codecs.share(monkeypatch.setattr)


class _Broken(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.seen: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        args = record.args if isinstance(record.args, tuple) else ()
        if any(isinstance(a, (TypeError, KeyError)) for a in args):
            self.seen.append(record.getMessage())


@pytest.fixture(autouse=True)
def _screens_get_every_name(request: pytest.FixtureRequest) -> Iterator[None]:
    if request.node.get_closest_marker("broken_screen"):
        yield
        return
    held, log = _Broken(), logging.getLogger(_SCREENS)
    log.addHandler(held)
    try:
        yield
    finally:
        log.removeHandler(held)
    assert not held.seen, "экран не собрался — обработчик не вернул показу взятое имя: " + "; ".join(held.seen)
