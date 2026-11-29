"""Заглушка соседа (`proto/client.py`) — только по операциям провода: помеченных `local` (`@internal` договора
агента) у неё нет, и договор, где у такой операции тип, которого кодек не передаёт, заглушку строит.

Цена ошибки: терминал или бот не может построить заглушку договора с внутренней операцией (`gw.channel`) и
обходит это перечнем операций руками; внутренняя операция у заглушки — вызов, который диспетчер не примет.
"""
from __future__ import annotations

import asyncio

import pytest

from awgbot.agent.access.model import ADMINS, CHAT, internal, rule, rule_of
from awgbot.agent.gw.channel import api as chan_api
from awgbot.proto.client import aremote, remote
from awgbot.proto.ops import act, local_of, ops_of, read, wire_ops

pytestmark = pytest.mark.unit


class Dead:
    via = "agent"

    def call(self, *_a, **_kw):
        raise AssertionError("заглушка позвала провод при постройке")


def test_the_channel_contract_builds_without_its_internal_operations():
    stub = remote(chan_api.Api, "gw.channel", Dead())
    internal_ops = {n for n, fn in ops_of(chan_api.Api, "gw.channel").items() if local_of(fn)}
    assert {"queue", "queue_drop"} <= internal_ops
    assert all(not hasattr(stub, n) for n in internal_ops)
    assert hasattr(stub, "state") and hasattr(stub, "server")


def test_the_async_stub_skips_them_too():
    stub = aremote(chan_api.Api, "gw.channel", Dead())
    assert not hasattr(stub, "queue") and asyncio.iscoroutinefunction(stub.state)


def test_internal_keeps_its_rule_and_marks_the_operation_local():
    class Api:
        @read
        @internal
        def inner(self) -> int: ...

        @read
        @rule(anyone=True)
        def outer(self) -> int: ...

    r = rule_of(Api.inner)
    assert r is not None and not r.roles and not r.anyone and not r.via
    assert local_of(Api.inner) and not local_of(Api.outer)
    assert set(wire_ops(Api, "m")) == {"outer"} and set(ops_of(Api, "m")) == {"inner", "outer"}


def test_a_rule_without_addressees_is_local_by_itself():
    """Пометку ставит само правило: `rule()` без ролей и без `anyone` — то же, что `@internal`."""
    class Api:
        @read
        @rule()
        def bare(self) -> int: ...

        @act
        @rule(ADMINS, via=CHAT)
        def opened(self) -> None: ...

    assert local_of(Api.bare) and not local_of(Api.opened)


def test_a_contract_of_only_internal_operations_gives_an_empty_stub():
    class Api:
        @act
        @internal
        def inner(self) -> None: ...

    assert wire_ops(Api, "m") == {}
    stub = remote(Api, "m", Dead())
    assert not hasattr(stub, "inner")
