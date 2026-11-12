"""Объём устройства после пересоздания его пира и после перезагрузки хоста —
прежним слоем целиком: смена ключей ставит новый пир с нулевыми счётчиками,
перезагрузка обнуляет все; база дельты в обоих случаях — с нуля.

Цена ошибки: счётчик нового пира, успевший до опроса перерасти базу прежнего,
даёт «новое − база» — месяц и предел недосчитаны на величину базы.
"""
from __future__ import annotations

import pytest

from awgbot.domain import gwsnapshot
from awgbot.infra import awg

pytestmark = pytest.mark.integration


@pytest.fixture()
def counters(monkeypatch, services):
    """Счётчики ядра по адресу устройства: дамп отдаёт их под нынешним ключом записи."""
    by_addr: dict[str, tuple[int, int]] = {}

    def show_dump(iface=None):
        out = []
        for d in services.db.list_all_devices():
            if d.address in by_addr:
                rx, tx = by_addr[d.address]
                out.append({"public_key": d.public_key, "rx": rx, "tx": tx, "last_handshake": None,
                            "allowed_ips": f"{d.address}/32"})
        return out

    monkeypatch.setattr(awg, "show_dump", show_dump, raising=False)
    monkeypatch.setattr(awg, "iface_addrs", lambda name=None: [], raising=False)
    return by_addr


def _month(services, device_id) -> int:
    return services.db.get_device(device_id).traffic_rx_month


def test_rekey_counts_the_new_peer_from_zero(services, fake_awg, make_active_client, counters):
    a = make_active_client(tg_id=1401, device_limit=3)
    dc = services.add_device(a.id, "d")
    counters[dc.address] = (1000, 0)
    services.poll_traffic()                                # база прежнего пира
    services.rekey_device(dc.device_id)
    counters[dc.address] = (1500, 0)                       # новый пир успел перерасти прежнюю базу
    services.poll_traffic()
    assert _month(services, dc.device_id) == 1500


def test_a_reboot_counts_the_counter_from_zero(services, fake_awg, make_active_client, counters, monkeypatch):
    boot = {"id": "DUMMY-boot-1"}
    monkeypatch.setattr(gwsnapshot, "boot_id", lambda: boot["id"])
    a = make_active_client(tg_id=1402, device_limit=3)
    dc = services.add_device(a.id, "d")
    counters[dc.address] = (1000, 0)
    services.poll_traffic()
    boot["id"] = "DUMMY-boot-2"
    counters[dc.address] = (1500, 0)
    services.poll_traffic()
    assert _month(services, dc.device_id) == 1500
