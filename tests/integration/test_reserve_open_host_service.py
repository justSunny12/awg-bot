"""Процесс открытия резерва — операциями службы хоста (`infra/rsvopenctl.py`, тело
агента `agent/reserve/move/openproc.py`): запуск, вторая строка, код завершения и
остановка идут вызовами `zone.open_*`, агент процессов не запускает.

Служба хоста — подставная (`core_inproc`, юнит процесса — `OpenUnit`), зона —
фикстура `host` из test_reserve_hosting.

Цена ошибки: гостевой экземпляр или шлюз, дошедшие до операций процесса открытия, —
код второй стороны пары или чужой роли запускает root-процесс с ключами пакета;
отказ службы хоста, принятый за «процесс умер» или «конверт передан», — срыв
переезда на ровном месте или ключ, который никто не получил; вход с секретами в
журнале агента.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.common import config
from awgbot.domain.services.reserve import openproc
from awgbot.infra import rsvopenctl, rsvzone
from awgbot.proto.errors import ApiError

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration.test_reserve_hosting import K_HEX, _taking, host, stdin_lines

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]

NEW = ("zone.open_start", "zone.open_send", "zone.open_state", "zone.open_stop")


def test_the_agent_launches_reads_and_stops_through_the_host_service(host, core_inproc, caplog):
    caplog.set_level(logging.DEBUG)
    svc = host.svc
    svc._rsvopen_launch({"k": K_HEX})
    host.spawn.rc = 2
    assert svc._rsvopen_exit()[0] == 2
    svc._rsvopen_stop()
    assert [c for c in core_inproc.calls if c in NEW] == ["zone.open_start", "zone.open_state", "zone.open_stop"]
    assert K_HEX not in caplog.text, "вход процесса в журнале агента"
    assert not hasattr(openproc, "subprocess") and not hasattr(openproc, "shutil"), "агент запускает процессы сам"


@pytest.mark.parametrize("who", ["guest", "gateway"])
def test_the_guest_and_the_gateway_are_refused_before_the_host_service(monkeypatch, core_inproc, who):
    if who == "guest":
        monkeypatch.setattr(config, "GUEST", True)
    else:
        monkeypatch.setattr(config, "ROLE", "gateway")
    for call in (lambda: rsvopenctl.start({}, await_k=False, pkg_bytes=0, db_bytes=0, rep_bytes=0),
                 lambda: rsvopenctl.send({"sealed": "ab"}), rsvopenctl.state, rsvopenctl.stop):
        with pytest.raises(rsvzone.ZoneError) as ei:
            call()
        assert ei.value.code == "", "отказ не свой — дошли до службы хоста"
    assert core_inproc.calls == []


def test_a_launch_the_host_service_refuses_gives_the_former_launch_failure(host, core_inproc):
    """Не поставлен юнит — прежний путь отказа запуска: зона свободна, хранилище снято,
    причина — со словами службы хоста и хвостом `systemd-run`."""
    host.spawn.popen_error = "Unit awg-bot-rsvopen.service already exists"
    why = host.svc.reserve_go_req_in(7, "button")
    assert "already exists" in why and host.svc.reserve_in() == "idle"
    assert host.zone.names()[-1:] == ["wipe"], host.zone.calls


def test_without_the_installer_the_launch_is_refused_and_nothing_runs(host, core_inproc):
    from awgbot.core.os.programs import AWG_BOT
    core_inproc.host.files.pop(AWG_BOT)
    why = host.svc.reserve_go_req_in(7, "button")
    assert why and host.svc.reserve_in() == "idle" and not host.spawn.popen
    assert "absent" in why, why


def test_the_second_line_the_host_service_does_not_wait_for_is_the_not_waiting_reason(host):
    """Память агента и службы хоста разошлась (служба хоста перезапущена, процесс
    запущен без ожидания) — та же причина, что у агента, который сам знает, что не ждёт."""
    svc = host.svc
    without_wait = svc._rsvopen_send({"sealed": "ab"})
    svc._rsvopen_launch({"k": K_HEX})
    svc.__dict__["_rsvopen_stdin_open"] = True
    assert svc._rsvopen_send({"sealed": "ab"}) == without_wait
    assert len(stdin_lines(host.spawn.popen[-1])) == 1


def test_the_second_line_when_the_host_service_does_not_answer_is_a_reason_and_no_pass(host, core_inproc):
    svc = host.svc
    assert svc.reserve_go_req_in(7, "button") == ""
    run = host.spawn.popen[0]
    core_inproc.host.on(("systemctl", "show", "awg-bot-rsvopen.service"),
                        ApiError("failed", {"cmd": "systemctl", "why": "timeout"}))
    why = svc._rsvopen_send({"sealed": "ab"})
    assert why and why != svc._rsvopen_send({"sealed": "ab"}), "не узнать — не «не ждёт»"
    assert len(stdin_lines(run)) == 1


def test_a_stop_the_host_service_refuses_is_a_journal_line_not_an_exception(host, core_inproc, caplog):
    caplog.set_level(logging.INFO)
    core_inproc.host.on(("systemctl", "stop", "awg-bot-rsvopen.service"),
                        ApiError("failed", {"cmd": "systemctl", "why": "timeout"}))
    openproc._rsvopen_stop()
    assert [r for r in caplog.records if r.name == openproc.log.name and "failed" in r.getMessage()], caplog.text


def test_after_a_failed_opening_the_unit_is_stopped_at_the_host_service(host):
    _taking(host)
    host.zone.status = {"step": "fail", "reason": "DUMMY"}
    host.svc.reserve_in_tick()
    assert host.spawn.unit.stops == 1


def test_the_guest_stop_is_silent_and_never_reaches_the_host_service(monkeypatch, core_inproc, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(config, "GUEST", True)
    openproc._rsvopen_stop()
    assert core_inproc.calls == [] and not [r for r in caplog.records if r.name == openproc.log.name]
