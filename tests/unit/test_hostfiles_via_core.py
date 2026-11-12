"""Конфиги AWG и выданные шлюзовые стороны линков процесс читает у службы хоста,
и её отказ не превращается в «пусто» там, где на ответе стоят таблица
файервола, пиры или ключи.

Каталоги этих файлов — root, и после смены пользователя процесса прямое
чтение отказало бы молча. Проверяется прежний слой над `LocalCore` (подставной
хост): что ответ доходит от службы хоста, что «файла нет» и «не прочитан» —
разные ответы, и что отказ поднимается до вызывающего.

Цена ошибки: сборка таблицы файервола без портов непрочитанных конфигов
закрывает вход интерфейсам и линкам у всех; копия без сторон линков выглядит
полной; пакет резерва без второго интерфейса — переезд без него; умолчание
вместо порта линка — ложное «порт изменён руками».
"""
from __future__ import annotations

import errno
import os
import logging

import pytest

from awgbot.common import config
from awgbot.core.iface.model import JOIN_STAMP
from awgbot.infra import coreclient, hostfiles, nftguard
from awgbot.infra.routing import rfpeer as rfp
from awgbot.proto.errors import RemoteError
from tests.corekit import File

pytestmark = pytest.mark.unit

LINK = f"{JOIN_STAMP}DUMMY\n[Interface]\nPrivateKey = DUMMY\nAddress = 10.99.99.1/30\nListenPort = 51821\nTable = off\n"
SERVER = "[Interface]\nPrivateKey = DUMMY\nAddress = 10.8.1.1/24\nListenPort = 43125\n"
PAIR = ("[Interface]\nPrivateKey = DUMMY\nAddress = 10.99.98.2/30\n\n[Peer]\nPublicKey = DUMMYPEER\n"
        "PresharedKey = DUMMYPSK\nAllowedIPs = 10.99.98.1/32\n")
SIDE = "[Interface]\nPrivateKey = DUMMY\nI1 = <b 0xdead>\n"


class _Refusing:
    """Служба хоста, которая не отвечает ни на что (`unavailable`)."""

    def __init__(self):
        self.calls = []

    @property
    def via(self):
        return "core"

    def call(self, method, params=None, **kw):
        self.calls.append(method)
        raise RemoteError("unavailable", {"why": "socket"}, via="core")


@pytest.fixture
def host(core_inproc, monkeypatch):
    """Конфиги — у службы хоста (подставной хост); процесс их сам не читает."""
    monkeypatch.setattr(config, "GUEST", False)
    awg = core_inproc.awg()
    awg.put("awg0", SERVER, up=False)
    awg.put("awglink", LINK, up=False)
    return core_inproc


def unreadable(core, monkeypatch, path):
    """Файл на подставном хосте есть, а не читается (`EACCES`)."""
    real = core.host.read

    def read(p, **kw):
        if p == path:
            raise PermissionError(errno.EACCES, "Permission denied", p)
        return real(p, **kw)
    monkeypatch.setattr(core.host, "read", read)


@pytest.fixture
def silent_core():
    refusing = _Refusing()
    coreclient.use(refusing)
    yield refusing


# ── таблица файервола хоста ──────────────────────────────────────────────────
def test_the_firewall_facts_come_from_the_host_service(host, monkeypatch):
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "")
    assert 43125 in nftguard.listen_ports() and 51821 in nftguard.listen_ports()
    assert nftguard.link_ifaces() == ["awglink"]
    assert nftguard.link_peer_addrs() == ["10.99.99.2"]
    assert nftguard.quarantine_ifaces(["awglink"]) == ["awglink"]
    assert "iface.heads" in host.calls


def test_an_unreadable_config_stops_the_table_instead_of_closing_its_port(host, monkeypatch):
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "")
    unreadable(host, monkeypatch, host.awg().path("awglink"))
    for fact in (nftguard.listen_ports, nftguard.link_ifaces, nftguard.link_peer_addrs):
        with pytest.raises(nftguard.GuardError):
            fact()
    with pytest.raises(nftguard.GuardError):
        nftguard.build_spec([])


def test_a_silent_host_service_stops_the_table_too(silent_core):
    with pytest.raises(nftguard.GuardError):
        nftguard.listen_ports()
    with pytest.raises(nftguard.GuardError):
        nftguard.collect.pair_link()


def test_the_pair_link_absent_is_no_fields_and_unreadable_is_a_refusal(host, monkeypatch):
    assert nftguard.collect.pair_link() == {}
    host.awg().put("awgpair", PAIR, up=False)
    assert nftguard.collect.pair_link()["pair_peer4"] == "10.99.98.1"
    unreadable(host, monkeypatch, host.awg().path("awgpair"))
    with pytest.raises(nftguard.GuardError):
        nftguard.collect.pair_link()


def test_the_pair_addresses_say_unknown_only_where_asked_to(host, monkeypatch, caplog):
    host.awg().put("awgpair", PAIR, up=False)
    assert rfp.pair_conf() == {"self4": "10.99.98.2", "peer4": "10.99.98.1", "pub": "DUMMYPEER"}
    unreadable(host, monkeypatch, host.awg().path("awgpair"))
    with pytest.raises(OSError):
        rfp.pair_conf(strict=True)
    with pytest.raises(OSError):
        rfp.allowed_ips_wide(True)                            # пиры в ядре по непрочитанному конфигу не правятся
    with caplog.at_level(logging.INFO, logger="awgbot.routing"):
        assert rfp.pair_conf() == {}
    assert "awgpair" in caplog.text or "линк пары" in caplog.text


# ── пути: что у службы хоста, что своё ───────────────────────────────────────
def test_text_by_path_goes_to_the_host_service_only_for_host_files(host, tmp_path):
    host.host.files["/root/gw-awglink.conf"] = File(SIDE.encode(), 0o600)
    assert hostfiles.text(f"{config.AWG_DIR}/awglink.conf").startswith(JOIN_STAMP)
    assert hostfiles.text("/root/gw-awglink.conf") == SIDE, "шлюзовая сторона — целиком"
    assert "PrivateKey =\n" in hostfiles.text(f"{config.AWG_DIR}/awg0.conf"), "конфиг сервера — без ключей"
    assert host.calls == ["iface.open_text", "files.side", "iface.open_text"]
    own = tmp_path / "copy" / "gw-awglink.conf"
    own.parent.mkdir()
    own.write_text("own", encoding="utf-8")
    assert hostfiles.text(str(own)) == "own" and len(host.calls) == 3, "свой файл процесс читает сам"


def test_absent_and_unreadable_are_the_old_errors_with_the_old_paths(host, monkeypatch):
    with pytest.raises(FileNotFoundError) as ei:
        hostfiles.side("awglink")
    assert ei.value.filename == "/root/gw-awglink.conf"
    unreadable(host, monkeypatch, host.awg().path("awglink"))
    with pytest.raises(PermissionError) as ei2:
        hostfiles.open_text("awglink")
    assert ei2.value.filename == f"{config.AWG_DIR}/awglink.conf"


def test_a_silent_host_service_is_neither_absent_nor_unreadable(silent_core):
    for call in (lambda: hostfiles.open_text("awglink"), lambda: hostfiles.side("awglink"), hostfiles.heads,
                 lambda: hostfiles.export("pair", "awgpair")):
        with pytest.raises(hostfiles.HostFilesRefused) as ei:
            call()
        assert not isinstance(ei.value, OSError)


# ── линки слотов ─────────────────────────────────────────────────────────────
def test_the_link_port_is_the_configs_and_unknown_is_not_the_default(host, monkeypatch):
    from awgbot.infra.db.schema import _link_conf_params
    assert _link_conf_params("awglink") == (51821, "10.99.99.0/30")
    assert _link_conf_params("awglink9") == (config.ROUTING_LINK_PORTS[0], config.ROUTING_LINK_CIDRS[0])
    unreadable(host, monkeypatch, host.awg().path("awglink"))
    with pytest.raises(OSError):
        _link_conf_params("awglink")


def test_the_join_stamp_unknown_is_not_no_stamp(host, monkeypatch, silent_core):
    from awgbot.domain.services.gwjoin.quarantine import GwJoinQuarantineMixin
    with pytest.raises(hostfiles.HostFilesRefused):
        GwJoinQuarantineMixin._gwjoin_stamped("awglink")


def test_the_join_stamp_is_read_at_the_host_service(host):
    from awgbot.domain.services.gwjoin.quarantine import GwJoinQuarantineMixin
    assert GwJoinQuarantineMixin._gwjoin_stamped("awglink") is True
    assert GwJoinQuarantineMixin._gwjoin_stamped("awglink9") is False


def test_the_gateway_side_reads_say_not_read_when_the_host_service_is_silent(services, silent_core):
    from awgbot.domain.services.gwchannel import cfg
    from awgbot.domain.services.types import ServiceError
    with pytest.raises(OSError) as ei:
        cfg._link_source("awglink")
    assert ei.value.errno == errno.EIO and ei.value.filename == "/root/gw-awglink.conf"
    with pytest.raises(ServiceError):
        services._link_privkey(None)
    gw = type("Gw", (), {"link_if": "awglink", "link_port": 443})()
    assert services.gateway_link_i1(gw) == (False, ""), "не узнать — не «I1 нет»"
    assert cfg._live_port(gw) == 443, "порт строки слота — согласованный"


def test_the_gateway_side_i1_is_read_at_the_host_service(services, host):
    host.host.files["/root/gw-awglink.conf"] = File(SIDE.encode(), 0o600)
    gw = type("Gw", (), {"link_if": "awglink"})()
    assert services.gateway_link_i1(gw) == (True, "<b 0xdead>")


# ── ключи: канал пары, пакет, копия ──────────────────────────────────────────
def test_the_pair_channel_key_comes_from_the_export_and_unknown_is_no_key(services, host, monkeypatch, caplog):
    host.awg().put("awgpair", PAIR, up=False)
    assert services.reserve_channel_secret() == "DUMMYPSK"
    assert "files.export" in host.calls
    unreadable(host, monkeypatch, host.awg().path("awgpair"))
    with caplog.at_level(logging.WARNING, logger="awgbot.services"):
        assert services.reserve_channel_secret() == "", "ключа нет — канала нет"
    assert caplog.records, "причина — в журнал"


def test_the_package_takes_both_interfaces_and_refuses_an_unreadable_one(services, host, monkeypatch):
    from awgbot.infra import awg
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "awg1")
    assert [n for n, _ in services._pkg_ifaces()] == ["awg0"]
    host.awg().put("awg1", SERVER, up=False)
    assert [n for n, _ in services._pkg_ifaces()] == ["awg0", "awg1"]
    assert "PrivateKey = DUMMY" in dict(services._pkg_ifaces())["awg1"], "пакет везёт конфиг с ключом"
    unreadable(host, monkeypatch, host.awg().path("awg1"))
    with pytest.raises(awg.AwgError):
        services._pkg_ifaces()


def test_the_package_without_the_server_config_refuses_in_the_old_words(services, host):
    from awgbot.infra import awg
    host.host.files.pop(host.awg().path("awg0"))
    with pytest.raises(awg.AwgError) as ei:
        services._pkg_ifaces()
    assert config.CONF_PATH in str(ei.value)


def test_the_backup_takes_the_link_sides_and_refuses_an_unreadable_one(services, host, make_active_client,
                                                                     monkeypatch):
    dev = services.add_device(make_active_client(device_limit=3).id, "pi")
    services.db.gateway_add(dev.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    host.host.files["/root/gw-awglink.conf"] = File(SIDE.encode(), 0o600)
    names = [n for n, _ in services.backup_extra()]
    assert names == ["awg/awg0.conf", "root/gw-awglink.conf", "awg/awglink.conf"], names
    unreadable(host, monkeypatch, "/root/gw-awglink.conf")
    with pytest.raises(OSError):
        services.backup_extra()


# ── сетка вотчдога конфига ───────────────────────────────────────────────────
@pytest.mark.skipif(os.geteuid() == 0, reason="root видит закрытый каталог — отказа не будет")
def test_the_watcher_net_sees_a_hand_edit_through_the_host_service_when_the_directory_is_closed(host, tmp_path):
    """Каталог конфигов закрыт процессу (`EACCES` на время правки): сетка сверяет
    отпечаток конфига у службы хоста — правка руками дошла бы до сверки."""
    from awgbot.runtime import watcher
    closed = tmp_path / "closed"
    closed.mkdir()
    (closed / "awg0.conf").write_text(SERVER, encoding="utf-8")
    assert isinstance(watcher._stamp(str(closed / "awg0.conf")), float), "свой каталог — время правки, как было"
    closed.chmod(0)
    try:
        first = watcher._stamp(str(closed / "awg0.conf"))
        assert isinstance(first, str) and "iface.open_text" in host.calls
        assert watcher._stamp(str(closed / "awg0.conf")) == first, "без правки отметка та же"
        host.awg().put("awg0", SERVER + "\n[Peer]\nPublicKey = DUMMY\n", up=False)
        assert watcher._stamp(str(closed / "awg0.conf")) not in (first, None), "правка — новая отметка"
    finally:
        closed.chmod(0o700)


def test_the_watcher_net_skips_a_turn_when_the_host_service_is_silent(silent_core, tmp_path, monkeypatch):
    from awgbot.runtime import watcher

    def denied(path, *a, **kw):
        raise PermissionError(errno.EACCES, "Permission denied", path)
    monkeypatch.setattr(watcher, "os", type("Os", (), {"stat": staticmethod(denied), "path": os.path}))
    assert watcher._stamp(str(tmp_path / "awg0.conf")) is None, "не узнать — ход пропущен, а не «правка»"

