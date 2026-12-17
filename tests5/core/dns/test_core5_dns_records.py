"""`dns.records_put` — записи резолвера администратора (сервисы SMB локальных сетей шлюзов для
устройств администратора в туннеле): файл целиком, проверка конфига экземпляра резолвером,
перезапуск; не принят — прежний файл.

Цена ошибки: запись не по форме в файле резолвера — строка dnsmasq от root из присланного
каналом; два сервиса на один адрес и порт — клиент администратора открывает не ту шару;
непринятый файл, оставшийся на месте, — резолвер администратора не поднимается, и устройства
администратора теряют DNS целиком; те же записи с перезапуском на каждом такте — разрывы DNS;
юнит экземпляра, выключенный руками и не включённый записью, — после перезагрузки резолвера
администратора нет; постановка записей посреди установки экземпляра — проверка конфига видит
половину чужого хода, рестарты идут вперемешку.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.core.dns.model import SmbService
from awgbot.core.dns import records

from tests5.core.dns._make import ADMIN_CONF, ADMIN_SCRIPT, ADMIN_UNIT
from tests5.core.route._make import changed_files
from tests5.kit.core import outcome
from tests5.kit.core.client import CoreCaller

NAS = SmbService("NASPi5", "naspi5", "10.240.1.10", 445)
BACKUP = SmbService("Backup", "backup", "10.241.68.20", 445)
NETS = ("10.8.1.0/24", "10.8.1.7/32")
DG = "0123456789abcdef"


@pytest.fixture()
def admin(core_system):
    core_system.file(ADMIN_CONF, "listen-address=10.255.53.53\nserver=10.8.1.1\n")
    core_system.program("dnsmasq", out="dnsmasq: syntax check OK.\n")
    core_system.program("systemctl", out="active\n")
    return core_system


def _restarts(system):
    return [c for c in system.calls("systemctl") if "restart" in c.args and any(ADMIN_UNIT in a for a in c.args)]


def _put(core_as, services=(NAS, BACKUP), nets=NETS, digest=DG):
    return core_as("agent").call("dns.records_put", services=services, nets=nets, digest=digest)


def test_the_records_land_in_one_file_checked_and_restarted_once(core_system, core_as, admin):
    before = core_system.tree("/etc")
    assert _put(core_as) is True
    changed = {p: d for p, d in changed_files(before, core_system.tree("/etc")).items() if d is not None}
    assert len(changed) == 1, f"записи легли не одним файлом: {sorted(changed)}"
    text = next(iter(changed.values())).decode()
    for word in ("naspi5", "10.240.1.10", "backup", "10.241.68.20", DG, "0.1.8.10.in-addr.arpa"):
        assert word in text, (word, text)
    assert any("--test" in " ".join(c.args) for c in core_system.calls("dnsmasq")), "конфиг не проверен"
    assert len(_restarts(core_system)) == 1


def test_the_same_records_do_not_touch_the_resolver(core_system, core_as, admin):
    _put(core_as)
    files = core_system.tree("/etc")
    assert _put(core_as, services=(BACKUP, NAS)) is False
    assert core_system.tree("/etc") == files and len(_restarts(core_system)) == 1


def test_no_records_take_the_file_off(core_system, core_as, admin):
    before = core_system.tree("/etc")
    _put(core_as)
    assert _put(core_as, services=(), nets=()) is True
    assert core_system.tree("/etc") == before, "файл записей остался после пустого набора"


@pytest.mark.parametrize("fail", ["test", "restart"])
def test_a_file_the_resolver_refuses_is_failed_and_the_previous_comes_back(core_system, core_as, admin, fail):
    _put(core_as, services=(NAS,))
    files = core_system.tree("/etc")
    if fail == "test":
        core_system.program("dnsmasq", code=1, err="dnsmasq: bad option at line 3 of awg-smb.conf\n", has=["--test"])
    else:
        core_system.program("systemctl", code=1, err=f"Job for {ADMIN_UNIT}.service failed.\n", has=["restart"])
    assert core_as("agent").refused("dns.records_put", services=(NAS, BACKUP), nets=NETS, digest=DG).name == "failed"
    assert core_system.tree("/etc") == files


@pytest.mark.parametrize("bad", [
    SmbService(" NAS", "nas", "10.240.1.10", 445), SmbService("NAS  Pi", "nas", "10.240.1.10", 445),
    SmbService("NAS;rm", "nas", "10.240.1.10", 445), SmbService("NAS", "Nas", "10.240.1.10", 445),
    SmbService("NAS", "nas_1", "10.240.1.10", 445), SmbService("NAS", "nas", "10.240.1.300", 445),
    SmbService("", "nas", "10.240.1.10", 445),
], ids=["edge-space", "double-space", "semicolon", "upper-host", "underscore-host", "bad-addr", "empty"])
def test_a_record_out_of_shape_is_invalid_and_nothing_is_written(core_system, core_as, admin, bad):
    files = core_system.tree("/etc")
    assert core_as("agent").refused("dns.records_put", services=(bad,), nets=NETS, digest=DG).name == "invalid"
    assert core_system.tree("/etc") == files and _restarts(core_system) == []


def test_two_services_on_one_address_and_port_are_invalid(core_system, core_as, admin):
    twin = SmbService("Other", "other", NAS.addr, NAS.port)
    assert core_as("agent").refused("dns.records_put", services=(NAS, twin), nets=NETS, digest=DG).name == "invalid"


def test_without_the_admin_resolver_instance_it_is_unavailable(core_system, core_as):
    core_system.program("dnsmasq", out="")
    core_system.program("systemctl", out="")
    outcome.assert_refusal(core_as("agent").refused("dns.records_put", services=(NAS,), nets=NETS, digest=DG),
                           "unavailable", "admin_dns")


def test_the_records_reload_the_units_and_enable_the_instance_before_its_restart(core_system, core_as, admin):
    """Юнит экземпляра могли выключить руками: запись включает его снова (без перезапуска
    `enable`), юниты перечитываются — затем рестарт."""
    _put(core_as)
    steps = [c.args for c in core_system.calls("systemctl")]
    restart = next(i for i, a in enumerate(steps) if "restart" in a)
    before = steps[:restart]
    assert any("daemon-reload" in a for a in before), steps
    assert any("enable" in a and any(ADMIN_UNIT in x for x in a) and "--now" not in a for a in before), steps


def _ensure_gated(core_system, core_as):
    core_system.script(ADMIN_SCRIPT)
    core_system.program(ADMIN_SCRIPT, gate="install", out="ok\n", install=False)
    box = {}
    agent = core_as("agent")

    def run():
        box["ran"] = agent.call("dns.admin_ensure", upstream="10.8.1.1", addr="10.255.53.53")
    t = threading.Thread(target=run, daemon=True)
    t.start()
    core_system.wait_started(ADMIN_SCRIPT)
    return t, box


def test_records_while_the_instance_is_being_set_up_are_busy_and_touch_nothing(core_system, core_as,
                                                                               core_dispatcher, core_scaled, admin):
    core_scaled(records.RELOAD_S)
    files = core_system.tree("/etc")
    t, box = _ensure_gated(core_system, core_as)
    try:
        err = CoreCaller(core_dispatcher, "agent").refused("dns.records_put", services=(NAS,), nets=NETS, digest=DG)
        outcome.assert_refusal(err, "busy", "lock")
        assert core_system.tree("/etc") == files and _restarts(core_system) == []
        assert not any("--test" in c.args for c in core_system.calls("dnsmasq")), "конфиг проверен посреди установки"
    finally:
        core_system.open_gate("install")
        t.join(30)
    outcome.assert_ran(box["ran"], "ok")


def test_a_set_up_of_the_instance_while_records_are_put_is_busy_and_runs_no_script(core_system, core_as,
                                                                                   core_dispatcher, core_scaled,
                                                                                   admin):
    core_scaled(records.RELOAD_S)
    core_system.script(ADMIN_SCRIPT)
    core_system.program(ADMIN_SCRIPT, out="ok\n", install=False)
    core_system.program("dnsmasq", out="dnsmasq: syntax check OK.\n", gate="test", has=["--test"])
    agent = core_as("agent")
    box = {}

    def put():
        box["put"] = agent.call("dns.records_put", services=(NAS,), nets=NETS, digest=DG)
    t = threading.Thread(target=put, daemon=True)
    t.start()
    core_system.wait_started("dnsmasq")
    try:
        err = CoreCaller(core_dispatcher, "agent").refused("dns.admin_ensure", upstream="10.8.1.1",
                                                           addr="10.255.53.53")
        outcome.assert_refusal(err, "busy", "lock")
        assert core_system.calls(ADMIN_SCRIPT) == [], "установка экземпляра пошла посреди постановки записей"
    finally:
        core_system.open_gate("test")
        t.join(30)
    assert box["put"] is True
