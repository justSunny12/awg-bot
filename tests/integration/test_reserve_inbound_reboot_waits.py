"""Перезагрузка резерва посреди возврата и посреди ожидания факта записи DNS — сроки на монотонных
часах с признаком загрузки хоста (agent/reserve/move/inbound_back.py `_tick_releasing`,
`reserve_back_req_in`; inbound_recwait.py `_rec_try_observe`, `_take_rec_wait`, `_tick_rec_unknown`;
inbound.py `_tick_taking`).

После перезагрузки монотонные часы начинаются заново, и срок, записанный при хосте, загруженном
меньше часа назад, по одним часам лежит «ещё впереди». Признак загрузки рядом со сроком это узнаёт:
- возврат (`releasing`): реплики от гостя после перезагрузки не будет — срок ожидания вышел, первым же
  тактом основе уходит снимок с диска;
- ожидание факта смены записи: процесса открытия и зоны после перезагрузки нет — приём срывается с
  причиной перезапуска первым же тактом и до чтения факта (подтверждённая запись повела бы такт по
  зоне, которой нет); то же по факту — ни хода процесса, ни его юнита, — когда признака нет;
- запись прежнего вида (без признака) читается по одним часам, как прежде; без перезагрузки всё
  по-прежнему.

Мир — фикстуры host (test_reserve_hosting), boot и перезагрузка (test_reserve_inbound_reboot), открытие
до намерения смены записи (test_reserve_record_unknown).

Цена ошибки: возврат пользователей ждёт до часа реплику, которой нет; резерв после перезагрузки
включает режим serve и шлёт основе `up` по зоне, которой нет, — пользователи на адресе без клона.
"""
from __future__ import annotations

import pytest

from awgbot.domain.services.reserve import inbound, inbound_keep
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import sent
from tests.integration.test_reserve_hosting import _serving, host
from tests.integration.test_reserve_inbound_reboot import _downs, _reboot, boot
from tests.integration.test_reserve_record_unknown import IP, _killed, _open

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host", "boot"]


def _releasing(host) -> None:
    host.zone.rep.parent.mkdir(parents=True, exist_ok=True)
    host.zone.rep.write_bytes(b"\xaa\xbb")
    _serving(host)
    host.svc.reserve_back_req_in()
    assert host.svc.reserve_in() == "releasing"


# ── возврат: ожидание реплики ───────────────────────────────────────────────

def test_the_replica_deadline_is_stored_with_the_boot_of_the_host(host, boot):
    _releasing(host)
    inn = host.svc.rsv_get("rsv_in")
    assert inn.get("deadline_boot") == "boot-a" and float(inn.get("deadline") or 0) > host.clock.t


@pytest.mark.parametrize("long_up", [False, True], ids=["short-uptime", "long-uptime"])
def test_after_a_reboot_the_snapshot_from_the_disk_goes_on_the_first_tick(host, boot, long_up):
    _releasing(host)
    _reboot(host, boot, long_up=long_up)
    assert host.svc.reserve_in_tick() == [("send_released", {"gen": 7, "blob": "aabb"})]


def test_an_old_replica_deadline_without_the_boot_reads_by_the_clock(host, boot):
    _releasing(host)
    host.svc.rsv_update("rsv_in", deadline=host.clock.t + 60, deadline_boot=None)
    boot["id"] = "boot-b"
    assert host.svc.reserve_in_tick() == [], "срок прежнего вида — не по признаку"
    host.clock.advance(61)
    assert host.svc.reserve_in_tick() == [("send_released", {"gen": 7, "blob": "aabb"})]


def test_without_a_reboot_the_replica_wait_is_as_before(host, boot):
    _releasing(host)
    host.clock.advance(inbound.REPLICA_WAIT_S - 1)
    assert host.svc.reserve_in_tick() == []


# ── ожидание факта смены записи ─────────────────────────────────────────────

def _waiting(host, monkeypatch) -> None:
    """Процесс открытия погиб посреди неизвестного исхода смены записи — факт ждёт бот резерва."""
    _open(host, monkeypatch)
    host.dns.auth = [rm.OWN_IP]
    _killed(host)
    inn = host.svc.rsv_get("rsv_in")
    assert inn.get("rec_wait") and host.svc.reserve_in() == "taking", inn


def _failed_by_reboot(host, acts) -> None:
    assert host.svc.reserve_in() == "idle" and _downs(acts) == [inbound.REBOOT_REASON], acts
    assert "serve" not in host.zone.names() and "up" not in sent(acts), host.zone.calls
    assert {"teardown", "wipe"} <= set(host.zone.names()), host.zone.calls
    assert not host.svc.rsv_get("rsv_in").get("rec_done")


def test_the_record_limit_is_stored_with_the_boot_of_the_host(host, monkeypatch, boot):
    _waiting(host, monkeypatch)
    assert host.svc.rsv_get("rsv_in").get("rec_boot") == "boot-a"


@pytest.mark.parametrize("fact", [True, False], ids=["record-applied", "record-not-applied"])
def test_a_reboot_while_waiting_for_the_record_fails_before_reading_the_fact(host, monkeypatch, boot, fact):
    _waiting(host, monkeypatch)
    _reboot(host, boot, long_up=False)
    host.dns.auth = [IP] if fact else [rm.OWN_IP]
    reads = host.dns.auth_reads
    acts = host.svc.reserve_in_tick()
    _failed_by_reboot(host, acts)
    assert host.dns.auth_reads == reads, "факт прочитан после перезагрузки — такт пошёл бы по зоне, которой нет"


def test_without_the_boot_the_fact_of_no_process_fails_the_wait(host, monkeypatch, boot):
    """Признак загрузки не прочитан (или запись прежнего вида): ни хода процесса, ни юнита — срыв."""
    _waiting(host, monkeypatch)
    host.svc.rsv_update("rsv_in", rec_boot=None)
    _reboot(host, boot, long_up=False)
    boot["id"] = ""
    host.dns.auth = [IP]
    _failed_by_reboot(host, host.svc.reserve_in_tick())


def test_a_reboot_in_the_middle_of_the_intent_fails_at_once_without_waiting(host, monkeypatch, boot):
    """Перезагрузка, пока процесс ещё вёл смену записи (ожидания бота не было): первым тактом —
    срыв с причиной перезапуска, а не ожидание факта по зоне, которой нет."""
    _open(host, monkeypatch)
    _reboot(host, boot, long_up=False)
    host.dns.auth = [IP]
    reads = host.dns.auth_reads
    acts = host.svc.reserve_in_tick()
    _failed_by_reboot(host, acts)
    assert host.dns.auth_reads == reads


def test_without_a_reboot_the_wait_goes_on_as_before(host, monkeypatch, boot):
    _waiting(host, monkeypatch)
    host.dns.auth = [IP]
    host.clock.advance(2 * inbound_keep.KEEP_RETRY_S)          # чтение факта — раз в минуту ± 40 %
    host.svc.reserve_in_tick()
    inn = host.svc.rsv_get("rsv_in")
    assert host.svc.reserve_in() == "taking" and inn.get("rec_done") and inn.get("rec_moved"), inn
