"""Счётчики транзита второго сервера через свои шлюзы (`rf_transit`) — резерву: объём эпизода, когда вторая сторона ходит
через мои шлюзы; подпись — та, что ждёт узкий протокол `rfpeer.api.Transit`.

Цена ошибки: таблица учёта, которой нет, отдаётся нулями с поколением — объём эпизода считается от выдуманной базы;
перезагрузка хоста не меняет поколение — дельта отрицательная или двойная; отказ службы хоста или непрочитанная
загрузка выдаются за «счётчиков нет» с пустым поколением — следующая дельта ложится всем показанием; ↑ и ↓
перепутаны в итоге эпизода; чтение ставит таблицу учёта; операция названа иначе — резерв без переходника не
собирается; операция названа словом пометки вида и заслоняет её у операций ниже.
"""
from __future__ import annotations

import inspect

import pytest

from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.agent.reserve.rfpeer.api import Transit
from awgbot.agent.traffic import api as traffic_api
from awgbot.core.fw.model import ACCT_DN, ACCT_RFP_DN, ACCT_RFP_UP, ACCT_UP, AcctImage
from awgbot.proto.ops import kind_of, same_signature


def _image(handle: int, counters: dict[str, int]) -> AcctImage:
    return AcctImage(handle=handle, rules=6, counters=counters, up={}, dn={})


def test_the_operation_has_the_name_and_signature_of_the_transit_protocol():
    got = getattr(traffic_api.Api, "rf_transit", None)
    assert got is not None, "у traffic нет операции rf_transit — rfpeer не соберётся без переходника"
    same_signature("traffic.rf_transit", Transit.rf_transit, got)


def test_no_operation_shadows_a_kind_mark():
    """Операция с именем пометки вида (`read`, `act`) заслонила бы её в теле класса: операции ниже остались бы без
    вида."""
    names = [n for n, v in vars(traffic_api.Api).items() if inspect.isfunction(v) and not n.startswith("_")]
    assert not {"read", "act", "internal"} & set(names)
    assert all(kind_of(getattr(traffic_api.Api, n)) in ("read", "act") for n in names)


def test_without_the_table_it_is_none(w):
    w.acct.reset("fw.acct_get").answer("fw.acct_get", None)
    assert w.traffic.rf_transit() is None, "таблицы нет, а показания названы"


def test_the_transit_counters_and_the_generation(w):
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(7, {ACCT_UP: 900, ACCT_DN: 800, ACCT_RFP_UP: 120,
                                                                 ACCT_RFP_DN: 3400}))
    assert w.traffic.rf_transit() == (120, 3400, "boot-1:7"), "↑ — не к линкам слотов, ↓ — не обратно или поколение не то"


def test_without_the_pair_counters_it_is_zeros_with_the_generation(w):
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(3, {ACCT_UP: 10, ACCT_DN: 20}))
    assert w.traffic.rf_transit() == (0, 0, "boot-1:3")


def test_a_reboot_or_a_new_table_is_a_new_generation(w):
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(3, {ACCT_RFP_UP: 5, ACCT_RFP_DN: 6}))
    first = w.traffic.rf_transit()
    w.health.reboot()
    after_reboot = w.traffic.rf_transit()
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(4, {ACCT_RFP_UP: 5, ACCT_RFP_DN: 6}))
    after_flush = w.traffic.rf_transit()
    assert first is not None and after_reboot is not None and after_flush is not None
    assert len({first[2], after_reboot[2], after_flush[2]}) == 3, "перезагрузка или новая таблица — то же поколение"


def test_a_refused_table_read_is_a_refusal_not_none(w):
    w.acct.reset("fw.acct_get").refuse("fw.acct_get", "failed", why="exit", detail="DUMMY")
    with pytest.raises(HostRefused):
        w.traffic.rf_transit()


def test_an_unread_boot_is_a_refusal_not_an_empty_generation(w):
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(3, {ACCT_RFP_UP: 5, ACCT_RFP_DN: 6}))
    w.health.api.reset("boot").raises("boot", HostRefused(HostRefusal(op="host.boot", code="failed", why="read",
                                                                      detail="DUMMY")))
    with pytest.raises(HostRefused):
        w.traffic.rf_transit()


def test_the_read_puts_nothing(w):
    w.links.links = ["awglink"]
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(3, {ACCT_RFP_UP: 5, ACCT_RFP_DN: 6}))
    puts = len(w.acct.calls_of("fw.acct_put"))
    w.traffic.rf_transit()
    assert len(w.acct.calls_of("fw.acct_put")) == puts, "чтение счётчиков транзита поставило таблицу учёта"
