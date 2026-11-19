"""Расхождение «что стоит на шлюзе ≠ что выдал сервер» (`slots.md` II.3 `drift`, II.4, II.7, II.9 `slots.drift`):
настройки обвязки из блока `bundle` снимка и контракт линка — элементами `DriftItem{kind, key, mine, theirs}`;
событие `config_drift` — один раз на набор расхождений, `config_drift_cleared` — один раз при возврате; чтение
`drift` ничего не досчитывает и не пишет.

Цена ошибки: администратор не узнаёт, что на шлюзе руками поменяли обвязку (VPN-транзит молча не работает); или
получает одно и то же уведомление каждым тактом монитора; отбой приходит без уведомления до него.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import doc
from awgbot.proto import events_types
from awgbot.proto.errors import ApiError

from .._make import why
from ._make import Sess, bundle_of, first_doc, settled


def _settled(w, n=1, **slot):
    w.usable_slot(n, **slot)
    s = Sess(w, n)
    d = first_doc(s)
    settled(s, d, bundle=bundle_of(d), link_contract=doc.LINK_CONTRACT)
    return s, d


def _drift_events(w):
    return [(e.kind, e.fields.get("slot")) for e in w.events("slots").emitted
            if e.kind in ("evt_gateway_config_drift", "evt_gateway_config_drift_cleared")]


def test_a_matching_bundle_has_no_drift(w):
    _settled(w)
    dr = w.slots.drift(1)
    assert (dr.slot, dr.items, dr.cut) == (1, [], False)


def test_a_differing_value_is_an_env_item_with_both_sides(w):
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    s.settle()
    assert w.slots.drift(1).items == [m.DriftItem(kind="env", key="lan_mode", mine="0", theirs="1")]


def test_another_link_contract_is_a_contract_item(w):
    s, d = _settled(w)
    s.delta(link_contract="0")
    s.settle()
    assert [(i.kind, i.mine, i.theirs) for i in w.slots.drift(1).items] == [("contract", doc.LINK_CONTRACT, "0")]


def test_without_a_snapshot_there_is_no_drift_and_nothing_is_said(w):
    w.usable_slot(1)
    assert w.slots.drift(1).items == []
    w.tick("slots.drift")
    assert _drift_events(w) == []


def test_a_drift_is_said_once_and_its_return_cleared_once(w):
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    s.settle()
    w.tick("slots.drift")
    w.tick("slots.drift")
    ev = w.events("slots").of("evt_gateway_config_drift")
    assert len(ev) == 1, "одно и то же расхождение сказано каждым тактом"
    assert ev[0].fields["items"] == [{"kind": "env", "key": "lan_mode", "mine": "0", "theirs": "1"}]
    assert w.slots.drift(1).told is True
    s.delta(bundle=bundle_of(d))
    s.settle()
    w.tick("slots.drift")
    w.tick("slots.drift")
    assert _drift_events(w) == [("evt_gateway_config_drift", 1), ("evt_gateway_config_drift_cleared", 1)]
    assert w.slots.drift(1).told is False


def test_a_new_set_of_differences_is_said_again(w):
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    s.settle()
    w.tick("slots.drift")
    s.delta(bundle={**bundle_of(d), "lan_mode": "1", "lan_subnets": "192.168.99.0/24"})
    s.settle()
    w.tick("slots.drift")
    assert [k for k, _ in _drift_events(w)] == ["evt_gateway_config_drift"] * 2, "новый набор расхождений не сказан"


def test_no_all_clear_without_a_notice_before_it(w):
    """Расхождение пришло и ушло между тактами — ни уведомления, ни отбоя."""
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    s.delta(bundle=bundle_of(d))
    s.settle()
    w.tick("slots.drift")
    assert _drift_events(w) == []


def test_reading_drift_does_not_tell(w):
    """Чтение — чистое: `told` ставит только такт, событие выпускает только он."""
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    s.settle()
    assert w.slots.drift(1).told is False
    assert _drift_events(w) == []


def test_a_contract_drift_is_said_too(w):
    """Элемент без ключа обвязки (`contract`, `key` пусто) выпускается тем же событием — каталог обязан его
    принять."""
    s, _ = _settled(w)
    s.delta(link_contract="0")
    s.settle()
    w.tick("slots.drift")
    ev = w.events("slots").of("evt_gateway_config_drift")
    assert [i["kind"] for e in ev for i in e.fields["items"]] == ["contract"]


def test_the_catalog_takes_a_drift_item_without_a_key():
    """`DriftKey` допускает пустой ключ (`contract`, `admin_*`), а запись каталога `drift_item` обязана принять такой
    элемент — иначе строгая очередь отвергнет событие о расхождении контракта линка или аккаунтов."""
    item = {"kind": "contract", "key": "", "mine": doc.LINK_CONTRACT, "theirs": "0"}
    assert "" in get_args(m.DriftKey)
    assert events_types.fits("list<drift_item>", [item]), "каталог не принимает элемент расхождения без ключа"


def test_drift_of_a_missing_slot_is_no_slot(w):
    with pytest.raises(ApiError) as e:
        w.slots.drift(4)
    assert why(e) == ("failed", "no_slot")
