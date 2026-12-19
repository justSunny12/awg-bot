"""Расхождение «что стоит на шлюзе ≠ что выдал сервер» (`drift`, такт `slots.drift`):
настройки обвязки из блока `bundle` снимка и контракт линка (шлюз отверг конфиг линка текущего документа) —
элементами `DriftItem{kind, key, mine, theirs, name}`; событие `config_drift` — один раз на набор расхождений, которые канал
сам не закроет (шлюз на связи отверг раздел текущего документа, как в 4.2.0: прочее документ доставит сам),
`config_drift_cleared` — один раз при возврате; чтение `drift` ничего не досчитывает и не пишет.

Цена ошибки: администратор не узнаёт, что на шлюзе руками поменяли обвязку (VPN-транзит молча не работает); или
получает одно и то же уведомление каждым тактом монитора; отбой приходит без уведомления до него.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.reasons import Reason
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


def _refused(s, d, section="env"):
    """Шлюз на связи отверг раздел текущего документа: расхождение канал сам не закроет."""
    s.ack(d, failed={section: Reason("write", d="DUMMY")})
    s.settle()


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
    assert w.slots.drift(1).items == [m.DriftItem(kind="env", key="lan_mode", mine="0", theirs="1", name="")]


def test_a_refused_link_config_is_a_contract_item(w):
    """Контракт линка — шлюз отверг конфиг линка текущего документа (значений у элемента нет), как в 4.2.0."""
    s, d = _settled(w)
    _refused(s, d, "link")
    assert [(i.kind, i.key, i.mine, i.theirs) for i in w.slots.drift(1).items] == [("contract", "", "", "")]


def test_admin_devices_drift_by_their_addresses(w):
    """Устройства администратора — по адресам (как в 4.2.0): адрес у сервера, но не на шлюзе — `admin_missing`;
    на шлюзе адрес живого устройства другого профиля — `admin_alien`, адрес, за которым устройства нет, —
    `admin_gone`; ключа у таких элементов нет. Имя — у устройства, о котором известно; о последнем адресе не знает
    и история — имени нет."""
    mac = w.admin_device("Mac")
    s, d = _settled(w)
    other = w.user(2)
    with w.as_(2):
        phone = w.devices.add(other, "Phone")
    mine = {str(a) for a in w.devices.admin_addresses()}
    mac_addr, phone_addr, gone_addr = str(w.devices.get(mac).address), str(phone.address), "10.8.0.250"
    theirs = sorted(mine - {mac_addr}) + [phone_addr, gone_addr]
    s.delta(bundle={**bundle_of(d), "admin_ips": " ".join(theirs)})
    s.settle()
    items = w.slots.drift(1).items
    assert [i.kind for i in items][:1] == ["env"] and items[0].key == "admin_ips"
    assert {(i.kind, i.key, i.mine, i.theirs, i.name) for i in items[1:]} == {
        ("admin_missing", "", mac_addr, "", "Mac"), ("admin_alien", "", "", phone_addr, "Phone"),
        ("admin_gone", "", "", gone_addr, "")}


def _admin_drift(w):
    """Слот, у которого на шлюзе нет устройства «Mac» администратора, а лишним стоит снятое «Old»."""
    pi, mac, old = (w.admin_device(n) for n in ("Pi1", "Mac", "Old"))      # слот раньше: адрес снятого не займёт
    mac_addr, old_addr = str(w.devices.get(mac).address), str(w.devices.get(old).address)
    with w.as_(1):
        w.devices.remove(old)
    s, d = _settled(w, device=pi)
    mine = {str(a) for a in w.devices.admin_addresses()}
    s.delta(bundle={**bundle_of(d), "admin_ips": " ".join([*sorted(mine - {mac_addr}), old_addr])})
    _refused(s, d)
    return mac, mac_addr, old_addr


def test_the_event_names_the_admin_devices(w):
    """Событие несёт имена устройств: живого — нынешнее, снятого — последнее, из истории (как в 4.2.0); у элементов
    не об устройстве поля нет."""
    _mac, mac_addr, old_addr = _admin_drift(w)
    w.tick("slots.drift")
    (ev,) = w.events("slots").of("evt_gateway_config_drift")
    assert "name" not in ev.fields["items"][0]
    assert ev.fields["items"][1:] == [
        {"kind": "admin_missing", "mine": mac_addr, "theirs": "", "name": "Mac"},
        {"kind": "admin_gone", "mine": "", "theirs": old_addr, "name": "Old"}]


def test_a_rename_is_no_new_drift(w):
    mac, _mac_addr, _old_addr = _admin_drift(w)
    w.tick("slots.drift")
    with w.as_(1):
        w.devices.rename(mac, "Mac 2")
    w.tick("slots.drift")
    assert [k for k, _ in _drift_events(w)] == ["evt_gateway_config_drift"], "переименование сказано расхождением"
    assert "Mac 2" in [i.name for i in w.slots.drift(1).items]


def test_names_unread_leave_the_addresses(w, monkeypatch):
    """Имён не узнать — расхождение всё равно сказано, адресами."""
    _mac, mac_addr, old_addr = _admin_drift(w)

    def down(*_a):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(type(w.devices), "names", down)
    w.tick("slots.drift")
    (ev,) = w.events("slots").of("evt_gateway_config_drift")
    assert ev.fields["items"][1:] == [{"kind": "admin_missing", "mine": mac_addr, "theirs": ""},
                                      {"kind": "admin_gone", "mine": "", "theirs": old_addr}]


def test_without_a_snapshot_there_is_no_drift_and_nothing_is_said(w):
    w.usable_slot(1)
    assert w.slots.drift(1).items == []
    w.tick("slots.drift")
    assert _drift_events(w) == []


def test_a_drift_is_said_once_and_its_return_cleared_once(w):
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _refused(s, d)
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
    slot = {"id": 1, "name": "Pi1"}                  # поле `slot` события — ссылка `{id, name}`
    assert _drift_events(w) == [("evt_gateway_config_drift", slot), ("evt_gateway_config_drift_cleared", slot)]
    assert w.slots.drift(1).told is False


def test_with_the_routing_switched_off_the_drift_is_silent(w):
    """Как в 4.2.0: пока условная маршрутизация выключена администратором, о расхождении конфигурации шлюзов
    сервер молчит; включили — говорит."""
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _refused(s, d)
    w.up.set("traffic.on", False)
    w.tick("slots.drift")
    assert _drift_events(w) == [], "расхождение сказано при выключенной маршрутизации"
    w.up.set("traffic.on", True)
    w.tick("slots.drift")
    assert [k for k, _ in _drift_events(w)] == ["evt_gateway_config_drift"]


def test_a_new_set_of_differences_is_said_again(w):
    s, d = _settled(w)
    s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    _refused(s, d)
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
    """Элемент без ключа обвязки (`contract`) выпускается тем же событием — каталог обязан его принять."""
    s, d = _settled(w)
    _refused(s, d, "link")
    w.tick("slots.drift")
    ev = w.events("slots").of("evt_gateway_config_drift")
    assert [i["kind"] for e in ev for i in e.fields["items"]] == ["contract"]


def test_the_catalog_takes_a_drift_item_without_a_key():
    """`DriftKey` допускает пустой ключ (`contract`, `admin_*`), а запись каталога `drift_item` обязана принять такой
    элемент — иначе строгая очередь отвергнет событие о расхождении контракта линка или устройств администратора.
    Элемент без ключа идёт без поля `key`, без имени — без поля `name` (части записи необязательны)."""
    item = {"kind": "contract", "mine": "", "theirs": ""}
    assert "" in get_args(m.DriftKey)
    assert events_types.fits("list<drift_item>", [item]), "каталог не принимает элемент расхождения без ключа"


def test_drift_of_a_missing_slot_is_no_slot(w):
    with pytest.raises(ApiError) as e:
        w.slots.drift(4)
    assert why(e) == ("failed", "no_slot")
