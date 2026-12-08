"""Переехавшее устройство после слияния копии на хост с другим именем основного: запись основного несёт пустое имя
интерфейса, и конфиг выдаётся по основному этого хоста (сценарий people-2).

Цена ошибки: запись, переехавшая на окно, хранит явное имя окна; на хосте, где основной зовётся иначе, такой
полосы нет — конфиг не выдаётся, устройство потеряно.

Сборка — настоящий сервер (`assemble`); «другой хост» — тот же файл базы после шага слияния `main` другой линии
(строки `main` прочь) и с другим именем основного в настройке, как его кладёт слияние копии.
"""
from __future__ import annotations

import base64

from awgbot.agent.kernel.merging import Merging
from awgbot.agent.peers import _merge
from awgbot.agent.peers.model import AWG_INTERFACE
from awgbot.agent.peers.store import Store as PeersStore
from awgbot.core.iface.model import Params
from tests5.kit import FakeHost

from ._make import assemble

AT = "2026-01-01T00:00:00+00:00"


def _key(n: int) -> str:
    return base64.b64encode(bytes([n]) * 32).decode()


def _host() -> FakeHost:
    host = FakeHost().answer("iface.params", Params(pub=_key(0x01), port=51821, opts=()))
    host.answer("iface.psk", _key(0xAB))
    host.answer("iface.addrs", ("10.8.7.1/24",))
    return host


def test_a_moved_device_gets_its_config_on_a_host_with_another_main_name(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch, role="server", host=_host())
    (tmp_path / "etc" / "agent").mkdir(parents=True, exist_ok=True)      # каталог настроек агента — как у установки
    con = rig.kernel.conn()
    with rig.kernel.tx(owner="users"):
        con.execute("INSERT INTO clients (id, participant_id, name, device_limit, activation_status, is_service, "
                    "created_at, kind) VALUES (1, NULL, '', 0, 'active', 1, ?, 'owner')", (AT,))
        con.execute("INSERT INTO clients (id, participant_id, name, device_limit, activation_status, is_service, "
                    "created_at, kind) VALUES (2, NULL, 'Ann', 0, 'active', 0, ?, 'owner')", (AT,))
    with rig.kernel.tx(owner="devices"):
        device = con.execute("INSERT INTO devices (client_id, name, private_key, public_key, preshared_key, address, "
                             "iface, created_at) VALUES (2, 'Phone', ?, ?, ?, '10.8.2.2', 'awg1', ?)",
                             (_key(0x31), _key(0x32), _key(0xAB), AT)).lastrowid
    with rig.kernel.tx(owner="peers"):
        con.execute("INSERT INTO peer_iface VALUES ('awg1', 'moving', '10.8.2', ?)", (AT,))
    peers = rig.assembled.of("peers").api
    configs = rig.assembled.of("configs").api

    peers.iface_promote("awg1")                                  # финал: окно — основной, записи окна — без имени
    # другой хост: слияние копии снимает строки `main`, основной этого хоста называет его настройка
    _merge.mains(PeersStore(rig.kernel), Merging(same=False, other=None, fates={}, replaced=frozenset(), copy={}))
    rig.conf.put(AWG_INTERFACE, "awg7")

    got = configs.of_device(int(device))
    assert got is not None and _key(0x31) in str(got), "конфиг переехавшего устройства не выдан"
    assert [str(r[0]) for r in con.execute("SELECT iface FROM devices WHERE id = ?", (device,))] == [""], \
        "запись основного хранит явное имя"
