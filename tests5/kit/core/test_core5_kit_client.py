"""Клиент обвязки над диспетчером: кадр провода, класс в сессии, аргументы и ответ по
сигнатуре договора, дескрипторы, отказы и «зависание».

Диспетчер здесь — заглушка с тем же входом `handle(session, request, fds)`, что у диспетчера
`proto`: клиент обвязки проверяется без тела службы хоста.

Цена ошибки: клиент, который не передаёт класс, проверяет права не того клиента; ответ, не
сверенный с договором, пропускает тело, нарушившее форму; зависший вызов вешает весь прогон
вместо провала одного теста.
"""
from __future__ import annotations

import os
import threading

import pytest

from awgbot.core.host.model import Boot, PortHolder
from awgbot.core.model import Ran
from awgbot.proto import codec, hello
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import Response

from tests5.kit.core import contract
from tests5.kit.core.client import CoreCaller, Hung

BOOT = Boot("DUMMY-boot-id", "2026-11-19T12:00:00+00:00")


class Stub:
    """Диспетчер-заглушка: отвечает по таблице `answers[op] -> (result | ApiError, fds)`."""

    def __init__(self, answers):
        self.answers = answers
        self.seen = []
        self.release = threading.Event()

    def handle(self, session, request, fds):
        self.seen.append((session.client, request.method, dict(request.params), list(fds)))
        if request.method == "hello":
            return Response(request.id, codec.encode(hello.Welcome, hello.Welcome("4.9.0", "x" * 64, "core"))), []
        answer = self.answers[request.method]
        if callable(answer):
            answer = answer(request, fds)
        result, out = answer
        if isinstance(result, ApiError):
            return Response(request.id, error=result), []
        return Response(request.id, result, fds=len(out)), out


def test_the_caller_greets_once_with_its_class_and_part():
    stub = Stub({"host.boot": (codec.encode(Boot, BOOT), [])})
    c = CoreCaller(stub, "cli")
    c.call("host.boot")
    c.call("host.boot")
    assert [(s[0], s[1]) for s in stub.seen] == [("cli", "hello"), ("cli", "host.boot"), ("cli", "host.boot")]
    assert stub.seen[0][2]["part"] == "cli"


def test_arguments_go_by_the_signature_and_the_answer_comes_back_typed():
    stub = Stub({"host.port_busy": (codec.encode(PortHolder | None, PortHolder("nginx")), [])})
    got = CoreCaller(stub, "agent").call("host.port_busy", port=2222)
    assert got == PortHolder("nginx") and stub.seen[-1][2]["port"] == 2222


def test_an_answer_off_the_contract_fails_the_test():
    """Тело ответило не по форме (`Ran(ok)` без `how`) — провал, а не тихий проход."""
    stub = Stub({"host.awg_prune": ({"end": "ok", "how": None, "why": None, "warns": [], "text": ""}, [])})
    with pytest.raises(AssertionError, match="ran_ok"):
        CoreCaller(stub, "agent").call("host.awg_prune")


def test_a_well_formed_outcome_passes():
    stub = Stub({"host.awg_prune": (codec.encode(Ran[str], Ran("refused", why="awg_old_loaded")), [])})
    ran = CoreCaller(stub, "agent").call("host.awg_prune")
    assert ran == Ran("refused", why="awg_old_loaded")


def test_a_refusal_reaches_the_test_with_its_name_and_data():
    stub = Stub({"host.boot": (ApiError("denied", {"why": "class"}), [])})
    err = CoreCaller(stub, "open").refused("host.boot")
    assert isinstance(err, RemoteError) and (err.name, err.data) == ("denied", {"why": "class"})


def test_refused_fails_the_test_when_the_call_answers():
    stub = Stub({"host.boot": (codec.encode(Boot, BOOT), [])})
    with pytest.raises(AssertionError, match="ждали отказ"):
        CoreCaller(stub, "agent").refused("host.boot")


def test_a_descriptor_argument_reaches_the_dispatcher_as_a_copy_of_the_same_file():
    def take(request, fds):
        assert request.params["secret"] == 0
        os.lseek(fds[0], 0, os.SEEK_SET)
        assert os.read(fds[0], 100) == b"DUMMY:token\n"
        return codec.encode(bool, True) and ({"prev": False}, [])
    stub = Stub({"unit.adapter_put": take})
    fd = contract.scratch_fd(b"DUMMY:token\n")
    try:
        got = CoreCaller(stub, "agent").call("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)
    assert got.prev is False and len(stub.seen[-1][3]) == 1


def test_a_descriptor_answer_is_handed_to_the_test():
    def give(request, fds):
        return 0, [contract.scratch_fd(b"tar")]
    stub = Stub({"net.socket": give})
    fd = CoreCaller(stub, "agent").call("net.socket", purpose="guest_channel", port=40000)
    try:
        assert os.read(fd, 10) == b"tar"
    finally:
        os.close(fd)


def test_the_lazy_core_is_built_on_the_first_frame_and_only_once(monkeypatch):
    """Система настраивается до сборки: служба хоста собирается при первом кадре, одна на тест."""
    from tests5.kit.core import assembly
    from tests5.kit.core.fixtures import LazyCore
    built = []

    class Core:
        dispatcher = Stub({"host.boot": (codec.encode(Boot, BOOT), [])})

    monkeypatch.setattr(assembly, "assemble", lambda env: built.append(env) or Core())
    lazy = LazyCore({"AWG_CORE_ROOT": "/nowhere"})
    caller = CoreCaller(lazy, "agent")
    assert built == [] and not lazy.built
    caller.call("host.boot")
    caller.call("host.boot")
    assert built == [{"AWG_CORE_ROOT": "/nowhere"}] and lazy.built


def test_a_missing_entry_of_the_assembly_fails_with_its_name(monkeypatch):
    from tests5.kit.core import assembly
    monkeypatch.setattr(assembly, "ENTRY", "awgbot.core.model:no_such_entry")
    with pytest.raises(AssertionError, match="no_such_entry"):
        assembly.assemble({})


def test_a_call_that_never_returns_is_a_hung_failure_not_a_hung_run():
    """Потолок — параметр вызова; заглушка отпускается событием после проверки."""
    stub = Stub({})

    def block(request, fds):
        stub.release.wait(60)
        return codec.encode(Boot, BOOT), []
    stub.answers["host.boot"] = block
    try:
        with pytest.raises(Hung):
            CoreCaller(stub, "agent").call("host.boot", within=0.2)
    finally:
        stub.release.set()
