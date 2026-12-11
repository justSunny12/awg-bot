"""install/routing-host-setup.sh без nft или iptables: режимы, которые ставят правила, отказывают кодом
`tool_missing` с именем пакета до первого изменения; служба хоста читает этот код. Откат, показ плана и
незакреплённая обвязка идут без них, как раньше.

Цена ошибки: отказ с полпути (dummy поднят, резолвер перенастроен) и чужой причиной `nft_rejected` —
человек ищет ошибку в таблице, а на хосте просто нет программы.
"""
from __future__ import annotations

import pytest

from awgbot.core.os import scriptout
from tests5.kit.shcases import host as H
from tests5.kit.shkit import Case, run_case

pytestmark = pytest.mark.unit

UNIT = {H.UNIT: "[Unit]\n"}


def _case(name: str, argv: tuple[str, ...], absent: str, seed: dict | None = None) -> Case:
    return Case(H.S, name, argv, env=H.VALUES, seed=seed or {}, rules=H.UNITS, absent=(absent,))


@pytest.mark.parametrize("absent, package", [("nft", "nftables"), ("iptables", "iptables")])
@pytest.mark.parametrize("argv, seed", [(("--apply",), {}), (("--dns-table",), UNIT)])
def test_the_writing_modes_refuse_with_the_package_named_before_any_change(tmp_path, absent, package, argv, seed):
    snap = run_case(_case("no-tool", argv, absent, seed), tmp_path)
    assert snap["rc"] == 1, snap
    text = "\n".join(snap["stdout"] + snap["stderr"])
    assert scriptout.why_of(text) == "tool_missing", text
    assert any(f"apt install {package}" in s for s in snap["stderr"]), snap["stderr"]
    # до отказа — только чтения: кто запустил и замок обвязки
    assert {c["cmd"].split()[0] for c in snap["calls"]} <= {"id", "flock"}, snap["calls"]


@pytest.mark.parametrize("absent", ["nft", "iptables"])
@pytest.mark.parametrize("argv, seed", [(("--rollback",), UNIT), ((), {}), (("--dns-table",), {})])
def test_rollback_plan_and_an_unpinned_dns_table_go_without_the_programs(tmp_path, absent, argv, seed):
    """Откат снимает только то, что найдёт; план ничего не меняет; таблице перехвата без юнита обвязки
    стоять не положено — им программы правил не нужны."""
    snap = run_case(_case("no-tool-quiet", argv, absent, seed), tmp_path)
    assert snap["rc"] == 0, snap
    assert scriptout.why_of("\n".join(snap["stdout"] + snap["stderr"])) == "unknown"
