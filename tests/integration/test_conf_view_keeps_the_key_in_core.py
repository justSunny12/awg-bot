"""Сверка пиров, пиры-зонды кворума и опрос трафика не читают конфиг
интерфейса AWG сами: вид конфига без ключей (`awg.conf_view`,
`awg.iface_addrs`) отдаёт core.

Конфиг интерфейса несёт закрытый ключ сервера. Пока эти три пути читали файл
сами (`awg.read_file(awg.conf_path(…))`), ключ попадал в процесс бота раз в
минуту и дальше — в любую трассу или дамп его памяти. Здесь чтение конфига
ботом подменено записью в список и отказом (`tests/corekit.py:
watch_conf_reads`), а конфиг лежит файлом на подставном хосте core; каждый
тест рядом проверяет, что путь действительно отработал по конфигу (контроль:
иначе пустой список чтений был бы и у пути, который ничего не делал).

Цена ошибки: закрытый ключ интерфейса снова в процессе бота — с ним любой,
кто добрался до журнала или памяти бота, выдаёт себя за сервер.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.infra import awg
from awgbot.util import probenet, timeutil
from tests import eventto
from tests.corekit import watch_conf_reads, wg_form_keys, wgkey
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_quorum_common as qc

pytestmark = pytest.mark.integration
rsv = rc.rsv
quo = qc.quo

PRIV = wgkey("Priv")                    # закрытый ключ интерфейса в конфиге — заглушка
STRANGER = wgkey("Stranger")


def _conf(address, peers, priv=PRIV):
    return (f"[Interface]\nPrivateKey = {priv}\nAddress = {address}\nListenPort = 43125\n"
            + "".join(f"\n[Peer]\nPublicKey = {pub}\nAllowedIPs = {ip}/32\n" for pub, ip in peers))


def test_reconcile_peers_reads_no_interface_config_itself(services, fake_awg, make_active_client,
                                                          monkeypatch, core_inproc):
    wg_form_keys(monkeypatch, fake_awg)
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "awg1")
    services.ensure_admin_client()
    client = make_active_client(tg_id=7801)
    dev = services.db.get_device(services.add_device(client.id, "Тел").device_id)
    host = core_inproc.awg()
    host.put("awg0", _conf("10.8.1.1/24", [(dev.public_key, dev.address), (STRANGER, "10.8.1.77")]))
    host.put("awg1", _conf("10.9.1.1/24", [], priv=wgkey("Priv1")))
    reads = watch_conf_reads(monkeypatch)
    notes = eventto.fresh(services, services.reconcile_peers)
    assert reads == [], f"сверка сама прочитала конфиг интерфейса: {reads}"
    # контроль: сверка увидела и устройство, и чужого пира — по конфигу от core
    assert services.db.get_device(dev.id).missing_count == 0, "устройство не найдено в конфиге"
    assert any(n.fields.get("address") == "10.8.1.77" for n in notes), "чужой пир не замечен — сверка конфига не видела"
    assert {"iface.conf_peers", "iface.addrs"} <= set(core_inproc.calls), core_inproc.calls


def test_poll_traffic_reads_no_interface_config_itself(services, fake_awg, make_active_client,
                                                       monkeypatch, core_inproc):
    """Правило зондов опрос считает по адресам интерфейса: подсеть пользователей
    в блоке — устройства 169.254.88.x в онлайне (контроль: адреса пришли от core)."""
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "", raising=False)
    client = make_active_client(tg_id=7802, device_limit=5)
    ids = [services.db.create_device(client.id, f"b{i}", wgkey(f"U{i}"), "DUMMY", f"169.254.88.{i + 2}",
                                     private_key="DUMMY") for i in range(2)]
    devs = [services.db.get_device(i) for i in ids]
    core_inproc.awg().put("awg0", _conf("169.254.88.1/24", [(d.public_key, d.address) for d in devs]))
    now = int(timeutil.now().timestamp())
    dump = [{"public_key": d.public_key, "endpoint": None, "allowed_ips": f"{d.address}/32",
             "address": d.address, "last_handshake": now - 10, "rx": 1, "tx": 1} for d in devs]
    monkeypatch.setattr(awg, "show_dump", lambda iface=None: list(dump), raising=False)
    reads = watch_conf_reads(monkeypatch)
    services.poll_traffic()
    assert reads == [], f"опрос сам прочитал конфиг интерфейса: {reads}"
    assert services.db.get_state("online_count") == "2", \
        f"онлайн {services.db.get_state('online_count')}: адреса интерфейса до опроса не дошли"
    assert "iface.addrs" in core_inproc.calls, core_inproc.calls


def test_probe_peers_sync_reads_no_interface_config_itself(quo, monkeypatch):
    m = quo.reserve_quorum_refresh()
    quo.reserve_probes_refresh(m)
    reads = watch_conf_reads(monkeypatch)
    quo.reserve_probe_peers_sync(m)
    assert reads == [], f"сверка зондов сама прочитала конфиг интерфейса: {reads}"
    # контроль: пиры-зонды легли на awg0 — сверка зондов отработала по конфигу
    probes = [pub for pub, allowed in quo.awg_host.peers().items() if probenet.in_block(allowed)]
    assert probes, "пиров-зондов на awg0 нет — сверка зондов ничего не сделала"
    before = quo.awg_host.applied
    quo.reserve_probe_peers_sync(m)
    assert reads == [] and quo.awg_host.applied == before, "повтор сверки зондов переписал awg0 или читал конфиг"
