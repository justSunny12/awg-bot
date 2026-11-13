"""Сокет зонда кворума — после подъёма интерфейса зонда (runtime/quorum.py `QuorumRuntime.tick`,
`_probe_sock`).

Интерфейс зонда и его адрес поднимает такт домена (`zone.quo_up` службы хоста), сокет зонда открывает
она же (`net.socket`). Служба хоста — в том же процессе над подставным хостом (`core_inproc`) с
программами голосующего (`tests/quokit.py`); вход в пространство зондов (`core/os/netns.listen_in`)
подменён: сокет создаётся тем же путём, что в бою, только без setns, а отказ привязки — ошибкой ОС
на месте `bind`.

Цена ошибки: сокет, попрошенный до подъёма, — отказ привязки (адреса ещё нет) и полминуты без проб на
каждом старте и каждом новом зонде; повтор без предела — шум в журнале и лишняя работа каждые 5 с;
повтор не той ошибки — то же, а пространство не появится.
"""
from __future__ import annotations

import asyncio
import errno
import logging

import pytest

from awgbot.core.os import netns
from awgbot.infra import quoprobe
from awgbot.runtime import quorum as rq
from tests.quokit import QuoWorld
from tests.unit.test_quoprobe import CONF

pytestmark = pytest.mark.unit

NAME = "awgqah"
PLAN = {"responder": None, "probes": {NAME: {"node_addr": "127.0.0.1", "resp": "127.0.0.1", "port": 9}}}


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("QUO_CONF_DIR", raising=False)


@pytest.fixture()
def core(core_inproc):
    core_inproc.world = QuoWorld(core_inproc.host)
    return core_inproc


class _Svc:
    """Домен: такт поднимает интерфейс зонда фасадом службы хоста, как `reserve_probes_apply`."""

    def __init__(self):
        self.plan = PLAN
        self.ups = 0

    def quorum_runtime_plan(self):
        return self.plan

    def quorum_tick(self):
        quoprobe.up(NAME, CONF)
        self.ups += 1
        return []


def _bind(monkeypatch, refusals: int, err: int = errno.EADDRNOTAVAIL) -> list[str]:
    """Вход в пространство зондов: первые `refusals` привязок отказывают ошибкой `err`."""
    tries: list[str] = []

    def listen_in(path, make):
        tries.append(path)
        if len(tries) <= refusals:
            raise OSError(err, "DUMMY")
        return make()
    monkeypatch.setattr(netns, "listen_in", listen_in)
    return tries


async def test_the_probe_socket_is_asked_after_the_probe_interface_is_up(core, monkeypatch):
    _bind(monkeypatch, 0)
    rt = rq.QuorumRuntime(_Svc(), lambda a: asyncio.sleep(0))
    try:
        await rt.tick()
        assert core.calls == ["zone.quo_up", "net.socket"], core.calls
        assert set(rt._probes) == {NAME}
    finally:
        await rt.stop()


async def test_a_missing_address_right_after_the_bring_up_is_retried_once_at_once(core, monkeypatch, caplog):
    tries = _bind(monkeypatch, 1)
    rt = rq.QuorumRuntime(_Svc(), lambda a: asyncio.sleep(0))
    try:
        with caplog.at_level(logging.INFO, logger=rq.log.name):
            await rt.tick()
        assert len(tries) == 2 and core.calls == ["zone.quo_up", "net.socket", "net.socket"], core.calls
        assert set(rt._probes) == {NAME}, "повтор не открыл сокет"
        assert NAME not in rt._failed, "удачный повтор оставил ожидание 30 с"
        assert "EADDRNOTAVAIL" not in caplog.text, "удачный повтор оставил строку отказа"
    finally:
        await rt.stop()


async def test_a_second_refusal_is_logged_and_waits_for_the_retry_period(core, monkeypatch, caplog):
    tries = _bind(monkeypatch, 99)
    svc = _Svc()
    rt = rq.QuorumRuntime(svc, lambda a: asyncio.sleep(0))
    try:
        with caplog.at_level(logging.INFO, logger=rq.log.name):
            await rt.tick()
        assert len(tries) == 2, f"повторов не один: {len(tries)}"
        failed = [r for r in caplog.records if NAME in r.getMessage() and "EADDRNOTAVAIL" in r.getMessage()]
        assert len(failed) == 1 and failed[0].levelno == logging.INFO, caplog.text
        assert rt._probes == {} and NAME in rt._failed
        await rt.tick()
        await rt.tick()
        assert len(tries) == 2 and svc.ups == 3, "сокет просят снова раньше 30 с"
        rt._failed[NAME] -= 31
        await rt.tick()
        assert len(tries) == 4, "после 30 с — снова попытка и один повтор"
    finally:
        await rt.stop()


@pytest.mark.parametrize("err", [errno.EADDRINUSE, errno.EPERM])
async def test_another_refusal_is_not_retried_at_once(core, monkeypatch, err):
    tries = _bind(monkeypatch, 99, err)
    rt = rq.QuorumRuntime(_Svc(), lambda a: asyncio.sleep(0))
    try:
        await rt.tick()
        assert len(tries) == 1 and NAME in rt._failed
    finally:
        await rt.stop()


async def test_a_namespace_that_is_not_there_is_not_retried_at_once(core, monkeypatch):
    tries: list[str] = []

    def listen_in(path, make):
        tries.append(path)
        raise netns.NetnsError("no_ns")
    monkeypatch.setattr(netns, "listen_in", listen_in)
    rt = rq.QuorumRuntime(_Svc(), lambda a: asyncio.sleep(0))
    try:
        await rt.tick()
        assert len(tries) == 1 and NAME in rt._failed
    finally:
        await rt.stop()
