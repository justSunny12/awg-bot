"""Самопроверка обвязки стенда sshaccess: подставная служба хоста sshd отвечает по договору `core.host`.

Цена ошибки: «не удалось узнать» подставная служба хоста отдаёт пустым ответом — и тест трёх исходов порта sshd
проверяет не то.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.host import api as host_api
from awgbot.core.job import api as job_api

from ._make import JOB, Scene


def test_three_outcomes_of_the_listening_ports():
    scene = Scene(listening=(22, 2222))
    host = scene.host.of("host", host_api.Api)
    assert host.sshd_listening() == (22, 2222)
    scene.listening = ()
    assert host.sshd_listening() == ()
    scene.listening = None
    with pytest.raises(HostRefused) as e:
        host.sshd_listening()
    assert e.value.refusal.op == "host.sshd_listening"


def test_the_job_moves_sshd_only_when_it_ends_ok():
    scene = Scene(listening=(22,))
    host = scene.host.of("host", host_api.Api)
    job = scene.host.of("job", job_api.Api)
    assert host.sshd_port_put(2222).job == JOB
    assert job.wait(JOB, 50).ran.end == "ok" and scene.listening == (2222,)
    scene.job_end = ("refused", "sshd_check")
    host.sshd_port_put(2300)
    assert job.wait(JOB, 50).ran.why == "sshd_check" and scene.listening == (2222,)


def test_the_journal_keeps_the_order_of_the_table_and_sshd():
    scene = Scene(table=22)
    scene.firewall.ssh_port_put(2222)
    scene.host.of("host", host_api.Api).sshd_port_put(2222)
    assert scene.writes() == [("firewall.ssh_port_put", 2222), ("host.sshd_port_put", 2222)]
    assert scene.table == 2222
