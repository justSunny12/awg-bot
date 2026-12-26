"""Снятие обвязки шлюза (`--rollback`) без маршрута по умолчанию и без окружения.

Снятие зовут без окружения и глушат его вывод и код (снос из меню установщика, `awg-bot uninstall`, возврат
интерфейсов). Раньше оно стояло после определения интерфейса выхода: аренда DHCP потеряна — выход кодом 1 до
первого шага, а снос говорил «обвязка снята». На хосте оставались поднятый линк с ключом в конфиге, таблицы,
разрешения пересылки и файлы systemd. Без окружения имя линка было именем по умолчанию: у шлюза, перенесённого
с другим именем линка (оно есть в юните), снималась таблица защиты, а настоящий линк оставался поднятым без неё.

Настоящий `routing-gw-setup.sh --rollback` под подставными программами (`tests5/kit/shkit.py`).
"""
from __future__ import annotations

import pytest

from tests5.kit.shcases.gw import GWE, HC, HOST, JOIN_NFT, LIVE, link_conf
from tests5.kit.shkit import Case, run_case

pytestmark = pytest.mark.unit

S = "routing-gw-setup.sh"
UNIT = "/etc/systemd/system/awg-link-gw.service"
SEED = {**LIVE, f"{GWE}/join.nft": JOIN_NFT, f"{GWE}/guard.nft": "table\n",
        f"{GWE}/gateway.status": "GW_STATUS=confirmed\nUPLINK_IF=awg0\n",
        "/etc/systemd/system/awg-quick@awg0.service.d/awg-gw.conf": "[Unit]\n"}
NO_ROUTE = tuple(r for r in HOST if r["m"] != "ip route show default")


def _cmds(snap: dict) -> list[str]:
    return [c["cmd"] for c in snap["calls"]]


def _rollback(tmp, *, unit: str = "[Service]\n", links=("awglink", "awg0"), rules=HOST, seed=None) -> dict:
    snap = run_case(Case(S, "rollback-bare", ("--rollback",), seed={**SEED, UNIT: unit, **(seed or {})},
                         links=links, rules=rules), tmp)
    assert snap["rc"] == 0, snap["stdout"] + snap["stderr"]
    return snap


def test_without_a_default_route_the_rollback_removes_the_same_as_with_it(tmp_path):
    assert len(NO_ROUTE) == len(HOST) - 1, "правило маршрута по умолчанию в HOST сменилось — тест устарел"
    want = _rollback(tmp_path / "route")
    got = _rollback(tmp_path / "bare", rules=NO_ROUTE)
    assert got["gone"] == want["gone"], f"без маршрута снято не то же: {got['gone']} против {want['gone']}"
    for cmd in ("nft delete table inet awg_gw_guard", "nft delete table inet awg_gw_join",
                "systemctl disable --now awg-link-gw.service", "awg-quick down awglink", "systemctl daemon-reload"):
        assert cmd in _cmds(got), f"без маршрута по умолчанию не выполнено «{cmd}»: {_cmds(got)}"
    assert f"<R>{HC}/awglink.conf" not in got["tree"], "конфиг линка с ключом остался"


@pytest.mark.parametrize("line", ["Environment=LINK_IF=awgold", 'Environment="LINK_IF=awgold"'],
                         ids=["plain", "quoted"])
def test_without_the_environment_the_link_name_comes_from_the_unit(tmp_path, line):
    unit = f"[Service]\nEnvironment=CLIENT_SUBNET=10.8.1.0/24\n{line}\nEnvironment=AWG_GW_UNIT_RUN=1\n"
    snap = _rollback(tmp_path, unit=unit, links=("awgold", "awg0"),
                     seed={f"{HC}/awgold.conf": (link_conf(), 0o600)})
    assert "awg-quick down awgold" in _cmds(snap), f"линк из юнита не опущен: {_cmds(snap)}"
    assert "awg-quick down awglink" not in _cmds(snap), "опущен линк по имени по умолчанию, а не из юнита"
    assert f"<R>{HC}/awgold.conf" not in snap["tree"], "конфиг линка из юнита с ключом остался"


def test_the_link_name_given_by_the_environment_wins_over_the_unit(tmp_path):
    unit = "[Service]\nEnvironment=LINK_IF=awgold\n"
    snap = run_case(Case(S, "rollback-env", ("--rollback",), env={"LINK_IF": "awglink"},
                         seed={**SEED, UNIT: unit}, links=("awglink", "awg0"), rules=HOST), tmp_path)
    assert snap["rc"] == 0, snap["stdout"] + snap["stderr"]
    assert "awg-quick down awglink" in _cmds(snap) and "awg-quick down awgold" not in _cmds(snap), _cmds(snap)
