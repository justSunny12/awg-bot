"""Резерв перезагрузился посреди приёма пользователей основы (agent/reserve/move/inbound.py
`_tick_taking`, openproc `_rsvopen_gone`, `_host_boot`).

После перезагрузки хода процесса открытия нет (open.status лежит в /run), юнита у
службы хоста нет, а монотонные часы начались заново. Два независимых средства:
- факт: юнита нет и хода нет — открытие сорвано первым же тактом, причина — своя
  (перезапуск резерва); служба хоста не ответила — это «не узнать», такт ждёт;
- часы: срок шага записан вместе с признаком загрузки хоста; другая загрузка — срок
  вышел, как бы близко он ни лежал по часам; срок без признака — по одним часам.
Дальше — прежний путь срыва: юнит стоп, зона снята, основе `down`, отметка срыва
(пауза перед автоматическим переездом); новое открытие — по прежним правилам.

Процесс открытия — у подставной службы хоста (фикстура `host` из
test_reserve_hosting); перезагрузка — пустой ход, юнит, которого systemd не знает,
новый признак загрузки и агент без памяти о процессе.

Цена ошибки: резерв, загруженный незадолго до приёма, после перезагрузки до 35
минут стоит в приёме без процесса — пользователи основы без сервера, второго
открытия нет; молчание службы хоста, принятое за «юнита нет», — срыв живого
открытия посреди подъёма клона.
"""
from __future__ import annotations

import pytest

from awgbot.core.zone import opener as O
from awgbot.domain.services.reserve import inbound
from awgbot.infra import bootid
from awgbot.proto.errors import ApiError

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import sent
from tests.integration.test_reserve_hosting import _taking, host

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]

AGENT_MEMORY = ("_rsvopen_watch", "_rsvopen_stdin_open")


@pytest.fixture()
def boot(monkeypatch):
    """Признак загрузки хоста — подменяемый: `boot["id"]`."""
    cur = {"id": "boot-a"}
    monkeypatch.setattr(bootid, "read_boot_id", lambda path=bootid.BOOT_ID_PATH: cur["id"])
    return cur


def _reboot(host, boot, *, long_up: bool) -> None:
    """Хост перезагрузился: хода процесса нет, systemd юнита не знает, признак загрузки
    новый, агент начат заново, часы автоматов — с начала загрузки. `long_up` — до
    перезагрузки хост работал долго: срок шага по новым часам дальше часа впереди; иначе
    (записан при t=1000) — ближе часа, по часам его не отличить от настоящего."""
    host.zone.status = {}
    host.spawn.unit.launches.clear()
    host.spawn.rc = None
    for name in AGENT_MEMORY:
        host.svc.__dict__.pop(name, None)
    boot["id"] = "boot-b"
    host.clock.t = 30.0
    if long_up:
        host.svc.rsv_update("rsv_in", deadline=host.clock.t + 4 * 3600)


def _host_silent(core_inproc) -> None:
    core_inproc.host.on(("systemctl", "show", O.OPEN_SERVICE), ApiError("failed", {"cmd": "systemctl", "why": "timeout"}))


def _downs(acts) -> list[str]:
    return [a[2]["reason"] for a in acts if a[:2] == ("send", "down")]


def test_the_deadline_is_stored_with_the_boot_of_the_host(host, boot):
    _taking(host)
    inn = host.svc.rsv_get("rsv_in")
    assert inn.get("deadline_boot") == "boot-a" and float(inn.get("deadline") or 0) > host.clock.t


@pytest.mark.parametrize("long_up", [False, True], ids=["short-uptime", "long-uptime"])
def test_a_reboot_during_taking_fails_the_opening_on_the_first_tick(host, boot, long_up):
    _taking(host)
    host.zone.status = {"step": "clone_up"}
    host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "taking"
    _reboot(host, boot, long_up=long_up)
    acts = host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "idle", "после перезагрузки приём ждёт срок без процесса"
    assert _downs(acts) == [inbound.REBOOT_REASON], acts
    assert host.zone.names()[-2:] == ["teardown", "wipe"], host.zone.names()
    inn = host.svc.rsv_get("rsv_in")
    assert inn.get("reason") == inbound.REBOOT_REASON
    assert inn.get("fail_at") and inn.get("ended_auto") is False, "срыв без отметки — пауза кворума не та, что прежде"


def test_after_the_reboot_failure_the_next_opening_starts_by_the_same_rules(host, boot):
    _taking(host)
    _reboot(host, boot, long_up=False)
    host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "idle"
    assert host.svc.reserve_go_req_in(7, "button") == "", "второе открытие после срыва не запускается"
    assert host.svc.reserve_in() == "taking" and len(host.spawn.popen) == 1
    assert host.svc.rsv_get("rsv_in").get("deadline_boot") == "boot-b", "новый срок — на часах новой загрузки"


def test_a_silent_host_service_is_not_a_missing_unit(host, boot, core_inproc):
    """Хода нет, а служба хоста не ответила — не узнать; срок той же загрузки — ждать."""
    _taking(host)
    host.zone.status = {}
    for name in AGENT_MEMORY:
        host.svc.__dict__.pop(name, None)
    _host_silent(core_inproc)
    acts = host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "taking" and "down" not in sent(acts)
    assert "teardown" not in host.zone.names()


def test_a_silent_host_service_after_a_reboot_fails_by_the_boot_of_the_deadline(host, boot, core_inproc):
    _taking(host)
    _reboot(host, boot, long_up=False)
    _host_silent(core_inproc)
    acts = host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "idle" and _downs(acts) == [inbound.REBOOT_REASON], acts


def test_without_a_reboot_a_running_opening_changes_nothing(host, boot):
    _taking(host)
    host.zone.status = {"step": "clone_up"}
    for _ in range(2):
        acts = host.svc.reserve_in_tick()
        assert host.svc.reserve_in() == "taking" and "down" not in sent(acts)
    assert "teardown" not in host.zone.names()


def test_the_launch_window_of_this_agent_is_not_a_missing_unit(host, boot):
    """Запуск этого процесса агента ещё не поставил юнит: ход «launching», юнита нет — ждать."""
    svc = host.svc
    assert svc.reserve_go_req_in(7, "button") == ""
    host.spawn.unit.launches.clear()
    host.zone.status = {"step": "launching"}
    assert svc.reserve_in_tick() == [] and svc.reserve_in() == "taking"
    host.zone.status = {}
    svc._rsvopen_forget()                                 # запуск готовится заново: юнита ещё нет
    svc.reserve_in_tick()
    assert svc.reserve_in() == "taking"


def test_an_old_deadline_without_the_boot_reads_by_the_clock(host, boot):
    """Срок, записанный прежним выпуском (без признака загрузки): близкий — ждать,
    вышедший — прежняя причина, не перезапуск."""
    _taking(host)
    host.zone.status = {"step": "clone_up"}
    host.svc.rsv_update("rsv_in", deadline=host.clock.t + 600, deadline_boot=None)
    boot["id"] = "boot-b"
    host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "taking"
    host.svc.rsv_update("rsv_in", deadline=host.clock.t - 1)
    acts = host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "idle"
    assert _downs(acts) and _downs(acts) != [inbound.REBOOT_REASON], acts


def test_an_unreadable_boot_keeps_the_deadline_running(host, boot):
    _taking(host)
    host.zone.status = {"step": "clone_up"}
    boot["id"] = ""
    host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "taking"


def test_the_fact_alone_fails_the_opening_when_the_boot_is_not_readable(host, boot):
    """Признак загрузки не прочитан (срок — по одним часам и ещё идёт): юнита и хода нет —
    срыв по факту, не по сроку."""
    _taking(host)
    _reboot(host, boot, long_up=False)
    boot["id"] = ""
    acts = host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "idle" and _downs(acts) == [inbound.REBOOT_REASON], acts
