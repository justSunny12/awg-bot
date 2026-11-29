"""Классы клиентов службы хоста по реестру владения (`[op.*]` в `awgbot/proto/owners.toml`).

Служба хоста отвечает двум классам: `agent` (всё, кроме названного) и `cli` (root из
терминала: чтения скриптов установщика). Класс операции — данные реестра, а не «root — это агент».

Цена ошибки: запись реестра, открывающая `cli` действие над хостом, — команда root мимо
агента и его правил; запись на операцию, которой нет, — сторож молчит, а класс не тот.
"""
from __future__ import annotations

import pytest

from tests5.kit.core import contract

REG = contract.registry_ops()
CORE = {op: rec for op, rec in REG.items() if str(rec.get("owner", "")).startswith("core")}

# чтения и действия, открытые терминалу (аварийный путь при остановленном агенте и шаг S8 переходного пакета)
CLI_OPS = {
    "fw.host_state", "fw.host_set", "fw.host_accepted", "fw.drop_get", "fw.drop_live",
    "fw.drop_put",                                   # запрет закрытым из сценария восстановления, пока агент стоит
    "fw.gw_table", "fw.gw_forward", "fw.gw_local",
    "route.state", "dns.intercept_present", "unit.state", "unit.iface_state", "job.running", "update.state",
}


@pytest.mark.parametrize("op", sorted(CORE))
def test_each_record_names_an_operation_of_its_owner_module(op):
    module, name = op.split(".", 1)
    assert CORE[op]["owner"] == f"core.{module}", CORE[op]
    assert name in contract.ops(module), f"в договоре core.{module} нет операции {name}"


@pytest.mark.parametrize("op", sorted(CORE))
def test_each_record_keeps_the_agent_and_names_only_classes_of_the_host_service(op):
    clients = set(CORE[op]["clients"])
    assert "agent" in clients, f"{op}: запись реестра отняла операцию у агента"
    assert clients <= set(contract.CLASSES), f"{op}: класс вне классов службы хоста: {clients}"
    assert not {"guest", "bot"} & clients


def test_the_terminal_gets_exactly_its_list():
    assert {op for op in CORE if "cli" in CORE[op]["clients"]} == CLI_OPS


def test_the_terminal_has_no_actions():
    """Всё, что меняет хост, идёт через агента; у `cli` — только чтения, кроме запрета закрытым устройствам
    восстановленной копии: его ставит сценарий восстановления, пока агент стоит."""
    acts = {op for op in CLI_OPS if contract.kind(op) == "act"}
    assert acts == {"fw.drop_put"}, acts



@pytest.mark.parametrize("op, want", [
    ("job.wait", {"agent"}), ("job.running", {"agent", "cli"}),
    ("unit.state", {"agent", "cli"}), ("unit.iface_state", {"agent", "cli"}),
    ("unit.restart", {"agent"}), ("unit.adapter_put", {"agent"}), ("unit.adapter_on", {"agent"}),
    ("unit.adapter_settle", {"agent"}),
    ("unit.adapter_off", {"agent"}), ("files.export", {"agent"}), ("net.socket", {"agent"}),
    *[(op, {"agent"}) for op in contract.all_ops(("host",))],
])
def test_the_base_modules_open_their_operations_as_their_contract_says(op, want):
    """Классы операций `job`, `unit`, `files`, `net`, `host` — как в докстроках их договоров."""
    assert contract.clients(op) == want, op


def test_reads_marked_secret_are_the_agents_only():
    """Ответ-секрет (архив с ключами и токеном) уходит только агенту."""
    for op in contract.all_ops():
        if contract.secret(op) and contract.kind(op) == "read":
            assert contract.clients(op) == {"agent"}, op
