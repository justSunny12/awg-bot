"""Чтения, общие для разделов (`bot/reads.py`): правило пачки и все устройства профиля.

Свойства: пачка без отказов — ответы как есть; с отказами — наружу отказ с кодом пропавшего объекта экрана прежде
прочих, иначе первый; все устройства профиля дочитываются курсором ответа, страницей наибольшего размера, а первая
страница, пришедшая пачкой, второй раз не читается.

Цена ошибки: пропавший профиль на одном экране — всплывашка, на соседнем — внутренняя ошибка; карточка теряет
устройства со второй страницы или читает первую дважды.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices.model import NO_DEVICE
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import reads
from awgbot.proto import client
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Page


def failed(code: str) -> RemoteError:
    return RemoteError("failed", {"why": code})


def test_a_batch_without_refusals_is_the_answers_as_they_are():
    assert reads.batch_ok(("a", 1, None), NO_PROFILE) == ["a", 1, None]


@pytest.mark.parametrize("first", [NO_PROFILE, NO_DEVICE])
def test_the_code_of_the_gone_object_goes_before_the_others(first):
    other, gone = failed("busy_slot"), failed(first)
    with pytest.raises(RemoteError) as got:
        reads.batch_ok(["ok", other, gone], first)
    assert got.value is gone


def test_without_the_code_of_the_gone_object_the_first_refusal_goes_out():
    one, two = failed("x"), RemoteError("timeout", {})
    with pytest.raises(RemoteError) as got:
        reads.batch_ok([one, "ok", two], NO_DEVICE)
    assert got.value is one


class Devices:
    """`devices.list` по страницам: курсор — номер следующей страницы."""

    def __init__(self, pages: list[tuple[str, ...]]) -> None:
        self.pages = pages
        self.calls: list[tuple[int, int, int]] = []

    async def list(self, n: int, after: int, limit: int) -> Page[str]:
        self.calls.append((n, after, limit))
        nxt = after + 1 if after + 1 < len(self.pages) else None
        return Page(items=self.pages[after], next=nxt)


class Link:
    def __init__(self, devices: Devices) -> None:
        self.devices = devices

    def of(self, api: type, name: str) -> Devices:
        assert name == "devices"
        return self.devices


async def test_all_devices_are_read_by_the_cursor_of_the_answer():
    d = Devices([("a", "b"), ("c",), ("d",)])
    assert await reads.devices_all(Link(d), 5) == ["a", "b", "c", "d"]   # type: ignore[arg-type]
    assert d.calls == [(5, 0, reads.PAGE), (5, 1, reads.PAGE), (5, 2, reads.PAGE)]


async def test_the_first_page_of_a_batch_is_not_read_again():
    d = Devices([("a",), ("b",)])
    first: Page[str] = Page(items=("a",), next=1)
    assert await reads.devices_all(Link(d), 5, first) == ["a", "b"]      # type: ignore[arg-type]
    assert d.calls == [(5, 1, reads.PAGE)]


async def test_the_limit_is_the_deadline_of_the_call_and_not_only_of_the_wait():
    """Иначе по сроку кончается одно ожидание, а место у агента чтение держит до конца класса операции — минуты."""
    async def seen() -> int | None:
        return client._options.get().dl
    assert await reads.tried(seen(), limit=5.0) == 5000
    assert await reads.tried(seen()) is None and client._options.get().dl is None
