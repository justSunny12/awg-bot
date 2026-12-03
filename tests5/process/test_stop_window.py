"""Остановка и вызов провода на её пороге: признак остановки сверяется уже внутри работы процесса — вызов, прошедший
сверку, остановка видит начатым и ждёт его конца.

Цена ошибки: вызов, проверивший признак за миг до остановки, исполняется мимо ожидания — база и соединения
закрываются под ним, запись и ответ клиенту обрываются на полпути.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent import serve as agent_serve
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.wiring import Halt
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.frame import Request


class _Watched(Halt):
    """Признак остановки, который помнит, была ли работа начата в миг каждой сверки."""

    def __init__(self) -> None:
        super().__init__()
        self.flight = HostClient(lambda *a: object(), lambda: None).flight
        self.seen: list[bool] = []

    def is_set(self) -> bool:
        self.seen.append(self.flight.busy())
        return super().is_set()


def _wrapped(halt: _Watched) -> Any:
    inner = Dispatcher(classes=frozenset({"cli"}), primary=frozenset())
    return agent_serve._Halting(inner, halt, halt.flight)


def test_a_call_is_already_a_work_when_it_checks_the_stop():
    halt = _Watched()
    w = _wrapped(halt)
    w.handle(Session("cli"), Request("DUMMY.op", id=1))
    w.handle_batch(Session("cli"), [Request("DUMMY.a", id=2)])
    assert halt.seen == [True, True], "признак остановки сверен до начала работы — окно мимо ожидания"
    assert not halt.flight.busy()


def test_after_the_stop_the_closing_answer_releases_the_work():
    halt = _Watched()
    halt.set()
    w = _wrapped(halt)
    got, _ = w.handle(Session("cli"), Request("DUMMY.op", id=1))
    batch = w.handle_batch(Session("cli"), [Request("DUMMY.a", id=2)])
    assert (got.error.data.get("why"), batch[0].error.data.get("why")) == (agent_serve.CLOSING, agent_serve.CLOSING)
    assert not halt.flight.busy() and halt.flight.settle(0.05)
