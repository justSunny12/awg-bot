"""Правила операций slots по договору: кому открыта каждая операция, через какой вход, вид, класс времени,
секрет ответа и перечень `SERVED` по ролям.

Цена ошибки: смена ключей линка, снятие слота или выдача команды подключения (в ней закрытый ключ шлюзовой
стороны) открываются с терминала или пользователю; внутренняя операция модулей (`say`, `feeds_put`,
`device_put`) уходит на провод и её зовёт кто угодно; команда подключения или токен бота попадают в журнал
действий; гостевой экземпляр получает действие над линками, которых у него нет; шаг линка (до 110 с)
обрывается потолком мгновенной операции.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import ADMINS, CHAT, Rule, table
from awgbot.agent.slots import api as slots_api
from awgbot.proto.ops import kind_of, ops_of, secret_of, time_ms
from awgbot.common import timeouts

OPS = ops_of(slots_api.Api, "slots")

READS_ADMIN = ("list", "get", "can_add", "by_device", "links", "link", "rekey_state", "rekey_slots", "channels",
               "channel", "cfg", "drift", "lan", "lan_space", "peers", "peer_nets", "smb", "smb_tunnel", "own_lists",
               "keep", "joins", "join", "join_wait", "join_command", "join_peek", "candidates", "bot", "token_slots",
               "old_uplink")
ACTS_ADMIN = ("prefer", "label", "remove", "ping", "rekey", "rekey_cancel", "lan_nets", "lan_mode", "smb_tunnel_put",
              "join_issue", "join_code", "join_cancel", "join_bot_put", "bot_put", "bot_off", "update_start")
INTERNAL = ("base_link", "device_put", "link_state", "snapshot", "channel_alive", "channel_touch", "say", "lan_twins",
            "feeds_put", "feeds", "smb_sync", "keep_block", "keep_device_moved", "fw_links", "channel_ports",
            "channel_port", "trusted_addresses")
SCRIPT = ("remove", "rekey", "rekey_cancel", "lan_nets", "lan_mode", "smb_tunnel_put", "smb_sync", "join_issue",
          "join_code", "join_cancel")
SECRET = ("join_command", "join_issue", "join_bot_put", "bot_put")


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"slots": slots_api.Api}).items()}


def test_the_contract_has_62_operations_40_reads_and_22_acts():
    """Перечень операций закрыт: новая операция без решения — не по договору (`slots.md` II.3)."""
    assert set(OPS) == set(READS_ADMIN) | set(ACTS_ADMIN) | set(INTERNAL), "операции договора разошлись с таблицей"
    reads = {n for n, fn in OPS.items() if kind_of(fn) == "read"}
    acts = {n for n, fn in OPS.items() if kind_of(fn) == "act"}
    assert (len(OPS), len(reads), len(acts)) == (62, 40, 22)
    assert reads == set(slots_api._READS) and acts == set(slots_api._ACTS), "перечни _READS/_ACTS не по видам"


@pytest.mark.parametrize("op", READS_ADMIN)
def test_reads_are_for_the_admin_through_any_entry(rules, op):
    assert kind_of(OPS[op]) == "read", f"slots.{op}: не чтение"
    assert rules[op] == Rule(roles=ADMINS), f"slots.{op}: чтение не только администратору или с условием входа"


@pytest.mark.parametrize("op", ACTS_ADMIN)
def test_admin_actions_come_only_from_the_bot_chat(rules, op):
    """С терминала действия слотов не были открыты и не открываются (прежний перечень `BOT_ACTS`)."""
    assert kind_of(OPS[op]) == "act", f"slots.{op}: не действие"
    assert rules[op] == Rule(roles=ADMINS, via=CHAT), f"slots.{op}: действие открыто не из чата или не только администратору"


@pytest.mark.parametrize("op", INTERNAL)
def test_operations_for_modules_are_internal(rules, op):
    assert rules[op] == Rule(), f"slots.{op} открыта с провода"


def test_nothing_is_fenced_or_journaled_by_target(rules):
    """Ограждений и целей журнала действий у операций слотов нет (как в 4.2.0)."""
    assert not [n for n, r in rules.items() if r.fenced or r.target or r.anyone or r.unclaimed]


@pytest.mark.parametrize("op", SCRIPT)
def test_link_steps_have_the_script_time_class(op):
    assert time_ms(OPS[op]) == timeouts.CLASS_MS["script"], f"slots.{op}: шаг линка без класса «скрипт»"


def test_only_link_steps_have_the_script_time_class():
    longer = {n for n, fn in OPS.items() if time_ms(fn) == timeouts.CLASS_MS["script"]}
    assert longer == set(SCRIPT)


def test_the_command_and_the_tokens_are_secret_answers_and_nothing_else_is():
    """Команда подключения несёт закрытый ключ шлюзовой стороны, токен бота — сам секрет: в журнал не идут."""
    assert {n for n, fn in OPS.items() if secret_of(fn)} == set(SECRET)


def test_the_module_is_served_on_the_server_and_reads_only_on_the_guest():
    """Модуль есть только в сборке сервера; гостевому экземпляру — если резерв возьмёт — только чтения."""
    assert set(slots_api.SERVED) == {"server", "guest"}, "slots попал в сборку шлюза или пропал у сервера"
    assert set(slots_api.SERVED["server"]) == set(OPS)
    assert set(slots_api.SERVED["guest"]) == {n for n, fn in OPS.items() if kind_of(fn) == "read"}


@pytest.mark.parametrize("gone", ["card", "overview", "caps", "join_message", "resolver", "own_host_changed",
                                  "gw_slot", "switch", "active_gateway", "ping_forget", "agent_caps",
                                  "lan_off", "busy_slot", "trusted_ips"])
def test_dropped_operations_did_not_come_back(gone):
    """Сняты чистым листом и сведением (`slots.md` II.4): экранные виды, возможности шлюза, номер сообщения
    подключения, реакция настроек вызовом, переключение трафика у слотов."""
    assert gone not in OPS, f"slots.{gone} вернулась в договор"
