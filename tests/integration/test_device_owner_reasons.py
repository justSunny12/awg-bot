"""Причины блокировки устройства от владельца — прежним слоем целиком: перевод
устройства другому владельцу (в том числе привязка пира без профиля к человеку)
и рождение нового устройства у закрытого профиля.

Цена ошибки: переведённое устройство закрыто у человека с живой подпиской,
и снять это нечем — или работает у истёкшего, приостановленного, закрытого
администратором, исчерпавшего предел; устройство закрытого профиля, рождённое
открытым (процесс упал между записью и наследованием причин), работает насовсем:
такты причины профиля заново не раздают.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.blocks import ClientBlock, DeviceBlock
from awgbot.infra import awg
from awgbot.util import timeutil

pytestmark = pytest.mark.integration


def _expire(services, cid):
    now = timeutil.now()
    services.set_subscription_dates(cid, now - timedelta(days=40), now - timedelta(days=1))


def _mask(services, device_id) -> int:
    return int(services.db.get_device(device_id).block_reason)


def test_from_an_expired_owner_to_a_live_one_the_device_opens(services, fake_awg, make_active_client):
    a = make_active_client(tg_id=1301, device_limit=3)
    b = make_active_client(tg_id=1302, device_limit=3)
    dc = services.add_device(a.id, "d")
    _expire(services, a.id)
    assert dc.address in fake_awg.blocked
    services.reassign_device(dc.device_id, b.id)
    assert _mask(services, dc.device_id) == 0
    assert dc.address not in fake_awg.blocked
    services.check_expiry()
    services.reconcile_blocks(True)
    assert dc.address not in fake_awg.blocked


def _expired(services, cid):
    _expire(services, cid)


def _paused(services, cid):
    services.enter_admin_pause(cid, 0)


def _admin(services, cid):
    services.block_client_manual(cid, ClientBlock.ADMIN_SILENT, False)


def _over(services, cid):
    services.agent.blocks.profile_put(cid, "traffic_profile", True)


@pytest.mark.parametrize("close", [_expired, _paused, _admin, _over], ids=["expired", "paused", "admin", "over"])
def test_from_a_live_owner_to_a_closed_one_the_device_closes(services, fake_awg, make_active_client, close):
    a = make_active_client(tg_id=1311, device_limit=3)
    b = make_active_client(tg_id=1312, device_limit=3)
    close(services, b.id)
    dc = services.add_device(a.id, "d")
    assert dc.address not in fake_awg.blocked
    services.reassign_device(dc.device_id, b.id)
    assert _mask(services, dc.device_id) != 0
    assert dc.address in fake_awg.blocked
    services.check_expiry()
    services.reconcile_blocks(True)
    assert dc.address in fake_awg.blocked, "такт открыл переведённое устройство закрытого владельца"


def test_an_unknown_peer_bound_to_an_expired_person_closes(services, fake_awg, make_active_client):
    svc = services.db.get_service_client_id()
    did = services.db.create_device(svc, "app", "DUMMY-pub-unknown", "DUMMY-psk", "10.8.1.42")
    b = make_active_client(tg_id=1321, device_limit=3)
    _expire(services, b.id)
    services.reassign_device(did, b.id)
    assert _mask(services, did) == int(DeviceBlock.EXPIRY)
    assert "10.8.1.42" in fake_awg.blocked


def test_the_own_block_of_the_device_survives_the_move(services, fake_awg, make_active_client):
    a = make_active_client(tg_id=1331, device_limit=3)
    b = make_active_client(tg_id=1332, device_limit=3)
    dc = services.add_device(a.id, "d")
    services.block_device_manual(dc.device_id, DeviceBlock.USER, False)
    _expire(services, a.id)
    services.reassign_device(dc.device_id, b.id)
    assert _mask(services, dc.device_id) == int(DeviceBlock.USER)
    assert dc.address in fake_awg.blocked


def test_a_new_device_of_a_closed_profile_is_born_closed(services, fake_awg, make_active_client, monkeypatch):
    """Маска — со строкой, адрес закрыт до пира."""
    b = make_active_client(tg_id=1341, device_limit=3)
    _expire(services, b.id)
    order: list[str] = []
    add, block = awg.add_peer, awg.block_ip
    seen: dict[str, int] = {}

    def add_peer(pub, psk, ip, iface=None):
        order.append("peer")
        row = next(d for d in services.db.list_all_devices() if d.public_key == pub)
        seen["mask"] = int(row.block_reason)
        add(pub, psk, ip, iface)

    def block_ip(addr):
        order.append("block")
        block(addr)

    monkeypatch.setattr(awg, "add_peer", add_peer)
    monkeypatch.setattr(awg, "block_ip", block_ip)
    dc = services.add_device(b.id, "d")
    assert seen["mask"] == int(DeviceBlock.EXPIRY)
    assert order[:2] == ["block", "peer"]
    assert dc.address in fake_awg.blocked


class _Died(BaseException):
    """Процесс умер посреди добавления."""


def test_death_between_the_row_and_the_peer_leaves_no_open_device(services, fake_awg, make_active_client,
                                                                  monkeypatch):
    b = make_active_client(tg_id=1351, device_limit=3)
    _expire(services, b.id)

    def die(*_a, **_k):
        raise _Died()

    monkeypatch.setattr(awg, "add_peer", die)
    with pytest.raises(_Died):
        services.add_device(b.id, "d")
    rows = [d for d in services.db.list_devices(b.id)]
    assert len(rows) == 1
    assert int(rows[0].block_reason) == int(DeviceBlock.EXPIRY)
    assert rows[0].address in fake_awg.blocked


def test_a_peer_refused_after_the_block_leaves_no_orphan_block(services, fake_awg, make_active_client,
                                                               monkeypatch):
    b = make_active_client(tg_id=1361, device_limit=3)
    _expire(services, b.id)

    def refuse(*_a, **_k):
        raise awg.AwgError("DUMMY-refused")

    monkeypatch.setattr(awg, "add_peer", refuse)
    with pytest.raises(Exception):
        services.add_device(b.id, "d")
    assert services.db.list_devices(b.id) == []
    assert fake_awg.blocked == set()


def test_a_new_device_of_a_live_profile_does_not_touch_the_block(services, fake_awg, make_active_client,
                                                                 monkeypatch):
    b = make_active_client(tg_id=1371, device_limit=3)
    calls: list[str] = []
    monkeypatch.setattr(awg, "block_ip", lambda addr: calls.append(addr))
    dc = services.add_device(b.id, "d")
    assert calls == [] and _mask(services, dc.device_id) == 0
