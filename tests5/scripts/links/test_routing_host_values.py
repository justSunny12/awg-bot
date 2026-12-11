"""install/routing-host-setup.sh без значений обвязки: отказ кодом 3 только там, где значение
идёт в правила, таблицу перехвата или юнит; откат и показ плана идут без них. Юнит закрепления
читает значения файлом окружения службы хоста и после отказа «нет значений» не перезапускается.

Цена ошибки: умолчание вместо отказа — правила и перехват DNS для чужой подсети, у пользователей
нет DNS; отказ в откате — обвязку не снять при удалении; юнит без `RestartPreventExitStatus=3` —
перезапуск раз в 10 с бесконечно.
"""
from __future__ import annotations

import pytest

from tests5.kit.shcases import host as H
from tests5.kit.shkit import run_case

pytestmark = pytest.mark.unit

CASES = {c.name: c for c in H.CASES}


@pytest.mark.parametrize("name", ["apply.no-values", "install-unit.no-values", "dns-table.no-values"])
def test_the_modes_that_write_refuse_without_values(tmp_path, name):
    snap = run_case(CASES[name], tmp_path)
    assert snap["rc"] == 3, snap
    assert any("CLIENT_SUBNET" in s for s in snap["stderr"]), snap["stderr"]
    assert not any(c["cmd"].startswith(("nft ", "iptables", "systemctl")) for c in snap["calls"]), snap["calls"]


@pytest.mark.parametrize("name", ["rollback.no-values", "plan.no-values"])
def test_rollback_and_plan_go_without_values(tmp_path, name):
    snap = run_case(CASES[name], tmp_path)
    assert snap["rc"] == 0, snap


def test_the_unit_reads_the_env_file_and_does_not_restart_on_missing_values(tmp_path):
    snap = run_case(CASES["install-unit"], tmp_path)
    assert snap["rc"] == 0, snap
    text = snap["tree"][f"<R>{H.UNIT}"]["text"]
    assert any(ln.startswith("EnvironmentFile=-") and ln.endswith("/etc/awg-bot/core/routing.env") for ln in text), text
    assert "RestartPreventExitStatus=3" in text, text


def test_a_value_out_of_shape_is_its_own_code_not_that_of_a_bad_call(tmp_path):
    """Код 3 — только «нет значения / не по форме»: упавшая под `set -e` программа (ip выходит кодом 2)
    юнит закрепления повторит, а неизвестный аргумент остаётся кодом 2."""
    assert run_case(CASES["bad-subnet"], tmp_path / "a")["rc"] == 3
    assert run_case(CASES["bad-arg"], tmp_path / "b")["rc"] == 2


def _calls(snap) -> list[str]:
    return [c["cmd"] for c in snap["calls"]]


def test_the_dns_table_moves_the_input_permission_together_with_the_interception(tmp_path):
    """Перехват и его разрешение — одной парой: новая подсеть получает разрешение входа :53 до таблицы,
    прежняя теряет его после; прочая обвязка не трогается."""
    snap = run_case(CASES["dns-table.moved"], tmp_path)
    assert snap["rc"] == 0, snap
    calls = _calls(snap)
    add = [i for i, c in enumerate(calls) if c.startswith("iptables -t filter -I INPUT -s 10.8.1.0/24 -d 10.255.53.1 ")]
    drop = [i for i, c in enumerate(calls) if c.startswith("iptables -t filter -D INPUT -s 10.7.1.0/24 -d 10.255.53.1 ")]
    table = [i for i, c in enumerate(calls) if c.startswith("nft -f")]
    assert len(add) == 2 and len(drop) == 2 and len(table) == 1, calls
    assert max(add) < table[0] < min(drop), calls
    assert not any(" FORWARD " in c or c.startswith(("ip ", "systemctl")) for c in calls), calls


def test_the_dns_table_of_the_same_subnet_drops_nothing(tmp_path):
    snap = run_case(CASES["dns-table.with-unit"], tmp_path)
    assert snap["rc"] == 0, snap
    assert not any(c.startswith("iptables -t filter -D") for c in _calls(snap)), _calls(snap)


def test_a_rollback_without_values_leaves_what_it_cannot_name(tmp_path):
    """Без подсети правил по ней не найти, без адресов DNS конфигов не узнать, нужен ли dummy: откат их не
    трогает (dummy и адрес перехвата резолвера остаются), а юнит и таблицу перехвата снимает."""
    snap = run_case(CASES["rollback.no-values"], tmp_path)
    assert snap["rc"] == 0, snap
    calls = _calls(snap)
    assert not any(c.startswith("iptables") or c.startswith("ip link del") for c in calls), calls
    assert snap["tree"]["<R>" + H.INTERCEPT]["text"] == "seed", snap["tree"].keys()
    assert f"<R>{H.UNIT}" not in snap["tree"], "юнит закрепления не снят"
    assert any(c.startswith("nft delete table") for c in calls), calls
