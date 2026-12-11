"""install/routing-host-setup.sh --apply, шаг «лишний маршрут до подсети пользователей»: каждый маршрут
подсети мимо интерфейса AWG снимается по его же строке (тип, via, dev, proto, metric), connected через
интерфейс AWG не снимается никогда.

Цена ошибки: голый `ip route del <подсеть>` снимал первый попавшийся маршрут подсети — им мог оказаться
connected, и ответы пользователям уходили по лишнему маршруту в никуда.
"""
from __future__ import annotations

import pytest

from tests5.kit.shcases import host as H
from tests5.kit.shkit import Case, rule, run_case

pytestmark = pytest.mark.unit

NET = H.NET
ROUTES = (f"{NET} dev awg0 proto kernel scope link src 10.8.1.1\n"
          f"{NET} via 192.0.2.1 dev eth0\n"
          f"{NET} via 198.51.100.7 dev eth1 proto static metric 50\n"
          f"blackhole {NET} proto static\n")


def _dels(tmp_path, routes: str) -> list[str]:
    case = Case(H.S, "apply.stale-routes", ("--apply",), env=H.VALUES, seed=H.SYSCTL,
                rules=(*H.UNITS, rule(f"ip route show {NET}", out=routes), *H.OLD_RULES))
    snap = run_case(case, tmp_path)
    assert snap["rc"] == 0, snap
    return [c["cmd"] for c in snap["calls"] if c["cmd"].startswith("ip route del")]


def test_each_stale_route_is_removed_by_its_own_selectors_and_the_connected_one_stays(tmp_path):
    dels = _dels(tmp_path, ROUTES)
    assert dels == [f"ip route del {NET} via 192.0.2.1 dev eth0",
                    f"ip route del {NET} via 198.51.100.7 dev eth1 proto static metric 50",
                    f"ip route del blackhole {NET} proto static"], dels
    assert not [c for c in dels if "awg0" in c], dels


def test_without_a_stale_route_nothing_is_removed(tmp_path):
    assert _dels(tmp_path, f"{NET} dev awg0 proto kernel scope link\n") == []
