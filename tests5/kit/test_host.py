"""Самопроверка подставной службы хоста.

Цена ошибки: подставная служба хоста, которая отвечает на операцию, которой нет в её договоре,
принимает аргументы не по подписи или исход исполнения против его инвариантов (`ok` без `how`),
пропускает в стыковку сторону хоста модуля, которая на живом хосте получит `unknown_op`/`invalid`.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.core.fw import api as fw_api
from awgbot.core.host import api as host_api
from awgbot.core.job import api as job_api
from awgbot.core.job.model import Job
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from tests5.kit import FakeHost, Unprogrammed, refused

JOB = "DUMMY0123456789a"


def test_an_operation_answers_by_the_script_and_the_call_is_recorded():
    host = FakeHost()
    host.answer("host.sshd_listening", (22,)).answer("host.sshd_listening", ())
    side = host.of("host", host_api.Api)
    assert side.sshd_listening() == (22,)
    assert side.sshd_listening() == (), "второй исход сценария не отдан"
    assert host.ops() == ["host.sshd_listening", "host.sshd_listening"]


def test_a_refusal_is_the_host_refused_of_the_kernel_client():
    """Модуль получает отказ службы хоста той же формой, что от клиента ядра."""
    host = FakeHost()
    host.refuse("host.port_busy", "failed", why="exit", detail="DUMMY")
    with pytest.raises(HostRefused) as e:
        host.of("host", host_api.Api).port_busy(2222)
    assert e.value.refusal == HostRefusal(op="host.port_busy", code="failed", why="exit", detail="DUMMY"), \
        "отказ дошёл до модуля не той формы"


def test_an_unprogrammed_operation_fails_by_its_name():
    host = FakeHost()
    with pytest.raises(Unprogrammed, match=r"host\.port_busy\(port=2222\)"):
        host.of("host", host_api.Api).port_busy(2222)


def test_the_contract_must_be_of_the_named_module():
    """`of("host", fw.Api)` — сторона хоста взяла не тот договор: на хосте это `unknown_op`."""
    host = FakeHost()
    with pytest.raises(AssertionError, match="не того модуля"):
        host.of("host", fw_api.Api)
    with pytest.raises(AssertionError, match="нет модуля"):
        host.of("nosuch", host_api.Api)


def test_an_operation_out_of_the_contract_does_not_exist():
    host = FakeHost()
    with pytest.raises(AttributeError):
        host.of("host", host_api.Api).reboot()
    with pytest.raises(AttributeError):
        host.answer("host.reboot", None)


def test_arguments_pass_the_signature_and_the_wire_codec():
    """Порт 0 служба хоста отвергнет `invalid` — подставная тоже не примет."""
    host = FakeHost()
    host.answer("host.port_busy", None)
    side = host.of("host", host_api.Api)
    with pytest.raises(AssertionError, match="аргументы не по договору"):
        side.port_busy(0)
    with pytest.raises(AssertionError, match="не по подписи"):
        side.port_busy(22, 23)
    assert side.port_busy(port=22) is None
    assert host.calls_of("host.port_busy") == [{"port": 22}]


def test_an_outcome_against_the_invariants_of_ran_is_refused_when_written():
    """`ok` без `how` служба хоста не отдаёт — тест не подсунет такое модулю."""
    host = FakeHost()
    with pytest.raises(AssertionError, match="ответ не по договору"):
        host.answer("job.wait", Job(id=JOB, kind="sshdport", ran=Ran("ok")))
    host.answer("job.wait", Job(id=JOB, kind="sshdport", ran=Ran("ok", how="done")))


def test_the_long_read_connection_is_told_apart():
    host = FakeHost()
    host.answer("job.wait", Job(id=JOB, kind="sshdport", ran=None))
    host.waiting("job", job_api.Api).wait(JOB, 10)
    host.of("job", job_api.Api).wait(JOB, 10)
    assert host.long_reads == ["job.wait"], "длинное чтение не отличено от обычного вызова"


def test_reset_forgets_the_outcomes_of_one_operation_and_keeps_the_journal():
    """Сценарий «служба хоста ответила, затем отказала»: без `reset` новый исход встал бы в очередь за прежним."""
    host = FakeHost()
    host.answer("host.sshd_listening", (22,))
    side = host.of("host", host_api.Api)
    assert side.sshd_listening() == (22,)
    host.reset("host.sshd_listening").refuse("host.sshd_listening", "failed", why="exit")
    with pytest.raises(HostRefused):
        side.sshd_listening()
    host.reset("host.sshd_listening")
    with pytest.raises(Unprogrammed):
        side.sshd_listening()
    assert host.ops() == ["host.sshd_listening"] * 3, "журнал вызовов забыт вместе с исходами"
    with pytest.raises(AttributeError):
        host.reset("host.reboot")


def test_refused_is_the_refusal_the_client_gets():
    """Тело отпустило отказ службы хоста — клиент получает его формой хука диспетчера, а не исключение стороны
    хоста; отказ тела — как есть; операция, которая не отказала, — провал теста, а не «пустой отказ»."""
    host = FakeHost().refuse("host.port_busy", "failed", why="exit", detail="DUMMY")
    err = refused(host.of("host", host_api.Api).port_busy, 22)
    assert (err.name, err.data) == ("unavailable", {"via": "core", "op": "host.port_busy", "code": "failed",
                                                    "why": "exit", "detail": "DUMMY"})

    def own() -> None:
        raise ApiError("failed", {"why": "DUMMY"})
    assert refused(own).data == {"why": "DUMMY"}
    with pytest.raises(AssertionError, match="не отказала"):
        refused(lambda: None)
