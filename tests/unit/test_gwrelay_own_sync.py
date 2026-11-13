"""Сверка своих списков после правки из чата — порт `Relay` модуля шлюза (awgbot/runtime/gwrelay.py).

- цикл процесса назван: сверка — та же, что у прежнего экрана (`linkclient.own_changed`: под замком
  сверки канала, правки серверу), идёт в цикле, операция ждёт её итога из своего потока;
- цикла нет (сокета нет, сборка в тесте) или зовут из самого цикла — сверка здесь же, как без
  клиента канала: ждать цикл из его же потока — повиснуть навсегда;
- `online` — состояние сессии канала;
- замок SSH-доступа шлюза — один на процесс: прежнее имя у обёртки — тот же объект, что у модуля.

Цена ошибки: сверка мимо замка канала — две сверки разом пишут очередь правок наперегонки;
ожидание из потока цикла — бот шлюза замирает на первой же правке списка.
"""
from __future__ import annotations

import asyncio
import threading

import pytest

from awgbot.agent.gw.ssh import keys as ssh_keys
from awgbot.domain.gwssh import GwSshMixin
from awgbot.runtime import gwrelay, linkclient

pytestmark = pytest.mark.unit


class _Svc:
    def __init__(self) -> None:
        self.reconciled = 0

    def own_reconcile(self) -> bool:
        self.reconciled += 1
        return True


@pytest.fixture()
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    gwrelay.bind(lp)
    yield lp
    gwrelay.unbind()
    lp.call_soon_threadsafe(lp.stop)
    t.join()
    lp.close()


def test_without_a_loop_the_reconcile_runs_here():
    svc = _Svc()
    gwrelay.unbind()
    assert gwrelay.Relay(svc).own_changed() is True and svc.reconciled == 1


def test_with_a_loop_the_reconcile_of_the_channel_runs_in_it_and_its_outcome_is_awaited(loop, monkeypatch):
    svc = _Svc()
    where: list[object] = []

    async def own_changed(services):
        where.append((services, asyncio.get_running_loop()))
        return False
    monkeypatch.setattr(linkclient, "own_changed", own_changed)
    assert gwrelay.Relay(svc).own_changed() is False
    assert where == [(svc, loop)] and svc.reconciled == 0


def test_called_from_the_loop_itself_it_does_not_wait_on_itself(loop, monkeypatch):
    svc = _Svc()

    async def own_changed(services):
        raise AssertionError("ожидание цикла из его же потока")
    monkeypatch.setattr(linkclient, "own_changed", own_changed)

    async def inside():
        return gwrelay.Relay(svc).own_changed()
    assert asyncio.run_coroutine_threadsafe(inside(), loop).result() is True and svc.reconciled == 1


def test_online_is_the_state_of_the_channel_session(monkeypatch):
    monkeypatch.setattr(linkclient, "online", lambda: True)
    assert gwrelay.Relay(_Svc()).online() is True


def test_the_ssh_lock_is_one_per_process():
    assert GwSshMixin._ssh_lock is ssh_keys.LOCK
