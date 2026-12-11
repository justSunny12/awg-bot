"""Снос прошлой установки установщиком (`wipe_previous`) снимает юниты обвязки сервера и мимо её скрипта (копии
нет или она отказала) — так же, как `awg-bot uninstall`: юнит транзита, шаблон линков и его включённые
экземпляры; на шлюзе — юниты обвязки и своего резолвера VPN-транзита.

Цена ошибки: юнит транзита оставался на автозагрузке, и на загрузке он звал снятый скрипт, а новая служба
хоста по нему ставила бы таблицу перехвата.
"""
from __future__ import annotations

import pytest

from tests5.scripts._parts import _Host, _wipe
from tests5.scripts.install.test_uninstall_units import UNIT_DIR

pytestmark = pytest.mark.unit

SCRIPT = "/usr/local/sbin/routing-host-setup.sh"


@pytest.mark.parametrize("script", [None, "exit 1\n"], ids=["no-script", "script-fails"])
def test_the_wiping_installer_takes_the_routing_units_down_without_the_script(tmp_path, script):
    h = _Host(tmp_path)
    for name in ("awg-bot-routing.service", "awg-link@.service"):
        h.put(UNIT_DIR + name, "[Unit]\n")
    h.put(UNIT_DIR + "multi-user.target.wants/awg-link@awglink0.service", "[Unit]\n")
    if script is not None:
        h.put(SCRIPT, script, exe=True)
    r = _wipe(h)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    for name in ("awg-bot-routing.service", "awg-link@.service"):
        assert f"systemctl disable --now {name}" in calls and f"rm -f {UNIT_DIR}{name}" in calls, calls
    assert "systemctl disable --now awg-link@awglink0.service" in calls, calls


def test_without_unit_files_nothing_is_disabled_by_name(tmp_path):
    h = _Host(tmp_path)
    r = _wipe(h)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in h.calls() if "awg-bot-routing.service" in c or "awg-link@" in c], h.calls()


@pytest.mark.parametrize("script", [None, "exit 1\n"], ids=["no-script", "script-fails"])
def test_the_wiping_installer_takes_the_gateway_units_down_without_the_script(tmp_path, script):
    from tests5.scripts.install.test_uninstall_dnsmasq import _wipe_gw
    h = _Host(tmp_path)
    names = ("awg-link-gw.service", "awg-rsv-gw.service", "awg-gw-dns.service")
    for name in names:
        h.put(UNIT_DIR + name, "[Unit]\n")
    if script is not None:
        h.put("/usr/local/sbin/routing-gw-setup.sh", script, exe=True)
    r = _wipe_gw(h)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    for name in names:
        assert f"systemctl disable --now {name}" in calls and f"rm -f {UNIT_DIR}{name}" in calls, calls
    assert calls.index(f"rm -f {UNIT_DIR}awg-gw-dns.service") \
        < max(i for i, c in enumerate(calls) if c == "systemctl daemon-reload"), calls
