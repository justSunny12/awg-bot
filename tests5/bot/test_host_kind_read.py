"""Бот читает отказ службы хоста с видом задания (`kind`) — и в отказе операции агента, и полем ответа.

Цена ошибки: агент называет вид задания, а разбор бота отвергает незнакомый ключ — «занято заданием» становится
сбоем связи с агентом, ответ с отказом внутри (порт входа) не открывается вовсе.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused, api_error
from awgbot.agent.serve import ACTORS, CLASSES
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.sshaccess.model import PortFact
from awgbot.bot import errors as bot_errors
from awgbot.proto.client import remote
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, HostRefusal, RemoteError
from awgbot.proto.idem import MemoryIdem
from awgbot.proto.transport.inproc import InProc

KINDS = ["sshdport", ""]


class Port:
    def __init__(self, refusal: HostRefusal, *, refuse: bool) -> None:
        self.refusal, self.refuse = refusal, refuse

    def port(self) -> PortFact:
        if self.refuse:
            raise HostRefused(self.refusal)
        return PortFact(table=22, sshd="unknown", listening=[], why=self.refusal, drift=False)


def _bot(impl: Port) -> sshaccess_api.Api:
    def hook(e: BaseException) -> ApiError | None:            # как хук агента `refuse`: отказ службы хоста — его форма
        return api_error(e.refusal) if isinstance(e, HostRefused) else None
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"bot"}), actor_rules=ACTORS, idem=MemoryIdem(), refuse=hook)
    disp.add("sshaccess", sshaccess_api.Api, impl, only=frozenset({"port"}))
    wire = InProc(disp, client="bot", part="bot", via="agent")
    return remote(sshaccess_api.Api, "sshaccess", wire, actor=lambda: "telegram:1")


def _busy(kind: str) -> HostRefusal:
    return HostRefusal(op="host.sshd_listening", code="busy", why="job", kind=kind)


@pytest.mark.parametrize("kind", KINDS)
def test_the_bot_reads_a_host_refusal_with_the_kind_as_busy_of_the_host(kind):
    with pytest.raises(RemoteError) as got:
        _bot(Port(_busy(kind), refuse=True)).port()
    e = got.value
    assert (e.name, e.data.get("via"), e.data.get("code"), e.data.get("kind", "")) == ("unavailable", "core", "busy",
                                                                                       kind)
    assert bot_errors.kind_of(e) == "host_busy"


@pytest.mark.parametrize("kind", KINDS)
def test_the_bot_reads_an_answer_that_carries_a_refusal_with_the_kind(kind):
    fact = _bot(Port(_busy(kind), refuse=False)).port()
    assert fact.why == _busy(kind)
