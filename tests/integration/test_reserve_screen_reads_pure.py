"""Строка DNS-записи и блок голосов карточки считают без записи; запись — у тех, кто писал и прежде.

- свой адрес, найденный резолвом экрана, в состояние записи не пишется: он остаётся в памяти процесса и
  его запоминает первый же резолв с записью — из памяти, без нового резолва, и даже когда новый резолв
  не удался; совпал с запомненным — запоминать нечего;
- отметку «ключи голосования подтверждены» блок голосов не ставит (тот же ответ — «подтверждены»), её
  ставит счёт причин такта кворума;
- обе сборки проходят читающую транзакцию.

Цена ошибки: чтение экрана пишет — пачка экрана падает на записи в читающей транзакции, раздел не
открывается; адрес, найденный экраном, не запомнился никогда — при сбое резолва смена записи на себя
молча пропускается.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum import keys as qkeys
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


@pytest.fixture()
def fresh(mv):
    svc = mv.svc
    svc.__dict__.pop("_rsv_own_ip", None)
    svc.rsv_update("rsv_dns", own_last="", own_last_host="")
    return mv


def test_the_screen_finds_the_own_address_and_the_next_keeping_resolve_remembers_it(fresh):
    svc = fresh.svc
    with svc.agent.kernel.snapshot():
        assert svc.reserve_dns_screen_data()["own_ip"] == rm.OWN_IP
    assert not svc.rsv_get("rsv_dns").get("own_last"), "экран запомнил свой адрес"
    reads = fresh.dns.system_reads
    assert svc.reserve_own_ip() == rm.OWN_IP
    assert fresh.dns.system_reads == reads, "адрес из памяти экрана резолвится заново"
    assert (svc.rsv_get("rsv_dns")["own_last"], svc.rsv_get("rsv_dns")["own_last_host"]) == (rm.OWN_IP, rc.HOST_A)
    assert "unkept" not in svc.__dict__["_rsv_own_ip"]


def test_the_unkept_address_is_remembered_even_when_the_next_resolve_fails(fresh):
    svc = fresh.svc
    svc.reserve_dns_screen_data()
    fresh.clock.advance(3600)                                    # память устарела — резолв заново
    fresh.dns.system[rc.HOST_A] = []
    assert svc.reserve_own_ip() == rm.OWN_IP
    assert svc.rsv_get("rsv_dns")["own_last"] == rm.OWN_IP


def test_a_screen_resolve_equal_to_the_remembered_address_leaves_nothing_to_keep(fresh):
    svc = fresh.svc
    svc.rsv_update("rsv_dns", own_last=rm.OWN_IP, own_last_host=rc.HOST_A)
    svc.reserve_dns_screen_data()
    assert "unkept" not in svc.__dict__["_rsv_own_ip"]


def test_the_votes_block_answers_confirmed_without_marking_it(mv):
    svc = mv.svc
    svc.rsv_put("rsv_qkeys", {"on": True, "confirmed": False})
    token = qkeys.CONFIRM_KEEP.set(False)
    try:
        with svc.agent.kernel.snapshot():
            assert svc.reserve_quorum_keys_confirmed(True) is True
    finally:
        qkeys.CONFIRM_KEEP.reset(token)
    assert not svc.reserve_qkeys().get("confirmed"), "блок голосов поставил отметку"
    assert svc.reserve_quorum_keys_confirmed(True) is True       # счёт такта — с записью
    assert svc.reserve_qkeys().get("confirmed") is True


def test_the_votes_block_counts_the_off_reasons_without_writing(mv, monkeypatch):
    svc = mv.svc
    seen: list[bool] = []
    monkeypatch.setattr(svc, "reserve_quorum_off_reasons", lambda: seen.append(qkeys.CONFIRM_KEEP.get()) or ["keys"])
    with svc.agent.kernel.snapshot():
        block = svc.reserve_quorum_card()
    assert seen == [False] and block.get("why") == ["keys"]
    assert qkeys.CONFIRM_KEEP.get() is True, "отметка без записи пережила блок голосов"
