"""Самопроверка обвязки стенда `gw.sshaccess`: подставной хост шлюза отвечает по договорам `core.*` и пишет журнал.

Цена ошибки: «не удалось узнать» обвязка отдаёт пустым ответом — тест трёх положений порта sshd проверяет не то;
журнал теряет порядок — правило «таблица → sshd → возврат» проверяется вслепую.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.model import GwLocal
from awgbot.core.host import api as host_api
from awgbot.core.job import api as job_api
from awgbot.core.route import api as route_api

from ._make import JOB, LAN4, Names, Scene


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


def test_the_file_keeps_untouched_fields_and_says_whether_it_changed():
    scene = Scene(file={"ssh_port": 22, "ssh_filter": False})
    fw = scene.host.of("fw", fw_api.Api)
    assert fw.gw_local_put(GwLocal(ssh_port=2222)) is True
    assert fw.gw_local() == GwLocal(ssh_port=2222, ssh_filter=False)
    assert fw.gw_local_put(GwLocal(ssh_port=2222)) is False, "то же содержимое — «менялось»"


def test_sets_of_the_old_plumbing_are_refused_as_absent():
    scene = Scene(sets_absent=True)
    with pytest.raises(HostRefused) as e:
        scene.host.of("fw", fw_api.Api).gw_set_put("lan4", (LAN4,))
    assert (e.value.refusal.code, e.value.refusal.why) == ("invalid", "absent")


def test_the_job_moves_sshd_only_when_it_ends_ok_and_the_journal_keeps_order():
    scene = Scene(listening=(22,))
    host = scene.host.of("host", host_api.Api)
    job = scene.host.of("job", job_api.Api)
    scene.gw_host.reassert("ssh_port")
    assert host.sshd_port_put(2222).job == JOB
    assert job.wait(JOB, 50).ran.end == "ok" and scene.listening == (2222,)
    scene.job_end = ("refused", "sshd_check")
    host.sshd_port_put(2300)
    assert job.wait(JOB, 50).ran.why == "sshd_check" and scene.listening == (2222,)
    assert scene.port_writes() == [("reassert", "ssh_port"), ("sshd", 2222), ("sshd", 2300)]


def test_routes_refuse_when_unknown():
    scene = Scene(lan6=None)
    route = scene.host.of("route", route_api.Api)
    assert route.link_routes("eth0") == (LAN4,)
    with pytest.raises(HostRefused):
        route.link_routes6("eth0")


def test_names_answer_or_stay_silent():
    names = Names()
    names.answers["home.example.org"] = ["198.51.100.9"]
    assert names.resolve("home.example.org") == ["198.51.100.9"] and names.resolve("x.example.org") == []
    names.silent = True
    with pytest.raises(OSError):
        names.resolve("home.example.org")
