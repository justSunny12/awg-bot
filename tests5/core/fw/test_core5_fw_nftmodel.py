"""Подставное ядро nftables тестов модулей `fw`, `route`, `dns` (`_nft.py`): программа `nft`
на диске подставного корня с моделью ядра.

Цена ошибки: модель, которая принимает то, что настоящий nft отверг бы (правило на набор,
которого нет; адрес IPv6 в наборе IPv4; пересечение интервалов), делает зелёными тесты
тела, ставящего таблицу, которую ядро не возьмёт; модель, которая печатает не ту форму
JSON, — тесты чтений, проверяющие разбор, которого на хосте не будет; модель без
атомарности — «ядро не приняло, таблица прежняя» не проверяется вовсе.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from tests5.core.fw._nft import Nft

ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"}
GUARD = "inet awg_bot_guard"
TABLE = """table inet awg_bot_guard
delete table inet awg_bot_guard
table inet awg_bot_guard {
    set tunnel_nets4 {
        type ipv4_addr
        flags interval
        elements = { 10.8.1.0/24,
                     10.8.2.0/24 }
    }
    set tunnel_admin4 {
        type ipv4_addr
        elements = { 10.8.1.2 }
    }
    chain input {
        type filter hook input priority 0; policy drop;
        ct state established,related accept
        tcp dport { 22, 2222 } ip saddr @tunnel_admin4 accept
        tcp dport { 22, 2222 } ip saddr @tunnel_nets4 drop
    }
    chain postrouting {
        type nat hook postrouting priority 100; policy accept;
        ip saddr @tunnel_nets4 oifname "eth0" masquerade
    }
}
"""


def _nft(system, *args, stdin=None):
    return subprocess.run([str(system.path("/usr/sbin/nft")), *args], input=stdin,
                          stdin=None if stdin is not None else subprocess.DEVNULL, env=ENV, capture_output=True,
                          timeout=30)


@pytest.fixture()
def nft(core_system):
    return Nft(core_system)


def test_a_table_text_from_stdin_is_placed_and_listed_back_as_json(core_system, nft):
    done = _nft(core_system, "-f", "-", stdin=TABLE.encode())
    assert done.returncode == 0, done.stderr
    assert nft.set_elems(GUARD, "tunnel_nets4") == ["10.8.1.0/24", "10.8.2.0/24"]
    assert nft.chain(GUARD, "input")["policy"] == "drop"
    assert nft.rules(GUARD, "input")[0] == "ct state established,related accept"
    got = json.loads(_nft(core_system, "-j", "list", "table", "inet", "awg_bot_guard").stdout)["nftables"]
    sets = {i["set"]["name"]: i["set"] for i in got if "set" in i}
    assert sets["tunnel_nets4"]["elem"] == [{"prefix": {"addr": "10.8.1.0", "len": 24}},
                                            {"prefix": {"addr": "10.8.2.0", "len": 24}}]
    assert sets["tunnel_admin4"]["elem"] == ["10.8.1.2"]
    rules = [i["rule"] for i in got if "rule" in i]
    masq = [r for r in rules if r["chain"] == "postrouting"][0]["expr"]
    assert {"masquerade": None} in masq and {"match": {"op": "==", "left": {"meta": {"key": "oifname"}},
                                                       "right": "eth0"}} in masq


def test_a_check_parses_without_placing(core_system, nft):
    assert _nft(core_system, "-c", "-f", "-", stdin=TABLE.encode()).returncode == 0
    assert nft.tables() == [] and nft.loads(check=True, ok=True)[0]["text"] == TABLE


@pytest.mark.parametrize("bad", [
    "table inet t {\n chain c {\n ip saddr @nope accept\n }\n}\n",
    "table inet t {\n set s {\n type ipv4_addr\n elements = { 2001:db8::1 }\n }\n}\n",
    "table inet t {\n set s {\n type ipv4_addr\n flags interval\n elements = { 10.0.0.0/8, 10.1.0.0/16 }\n }\n}\n",
    "delete table inet t\n",
    "table inet t {\n chain c {\n jump nowhere\n }\n}\n",
])
def test_what_the_real_nft_would_refuse_is_refused_whole(core_system, nft, bad):
    nft.load("table inet keep {\n set s {\n type ipv4_addr\n elements = { 192.0.2.1 }\n }\n}\n")
    done = _nft(core_system, "-f", "-", stdin=bad.encode())
    assert done.returncode == 1 and b"Error" in done.stderr, done
    assert nft.tables() == ["inet keep"], "отвергнутая транзакция тронула ядро"


def test_commands_by_arguments_and_a_missing_table(core_system, nft):
    nft.load(TABLE)
    assert _nft(core_system, "add", "element", "inet", "awg_bot_guard", "tunnel_admin4", "{", "10.8.1.3", "}"
                ).returncode == 0
    assert nft.set_elems(GUARD, "tunnel_admin4") == ["10.8.1.2", "10.8.1.3"]
    assert _nft(core_system, "delete", "table", "inet", "awg_bot_guard").returncode == 0
    missing = _nft(core_system, "-j", "list", "table", "inet", "awg_bot_guard")
    assert missing.returncode == 1 and b"No such file or directory" in missing.stderr


def test_a_load_from_a_host_file_reads_it_under_the_root(core_system, nft):
    core_system.file("/etc/nftables.d/t.nft", TABLE)
    assert _nft(core_system, "-f", "/etc/nftables.d/t.nft").returncode == 0
    assert nft.tables() == [GUARD]


def test_failures_counters_and_dynamic_sets(core_system, nft):
    nft.load(TABLE)
    nft.fail("load", match="awg_bot_guard", times=1)
    assert _nft(core_system, "-f", "-", stdin=TABLE.encode()).returncode == 1
    assert _nft(core_system, "-f", "-", stdin=TABLE.encode()).returncode == 0, "отказ на один раз повторился"
    nft.count(GUARD, "tunnel_admin4", "10.8.1.9", 7)
    got = json.loads(_nft(core_system, "-j", "list", "set", "inet", "awg_bot_guard", "tunnel_admin4").stdout)
    elems = got["nftables"][1]["set"]["elem"]
    assert {"elem": {"val": "10.8.1.9", "counter": {"packets": 7, "bytes": 700}}} in elems
    nft.fail("list")
    assert _nft(core_system, "-j", "list", "table", "inet", "awg_bot_guard").returncode == 1


# ── проход по цепочке (`_verdict`) ───────────────────────────────────────────
NAT_ONLY = """table inet awg_bot_guard {
    set tunnel_nets4 { type ipv4_addr; flags interval; elements = { 10.8.1.0/24 } }
    set tunnel_admin4 { type ipv4_addr; elements = { 10.8.1.2 } }
    set tunnel_ssh4 { type ipv4_addr; flags interval; elements = { 10.8.1.7 } }
    chain input {
        type filter hook input priority 0; policy accept;
        ct state established,related accept
        tcp dport { 2222, 22 } ip saddr @tunnel_admin4 accept
        tcp dport { 2222, 22 } ip saddr @tunnel_ssh4 accept
        tcp dport { 2222, 22 } ip saddr @tunnel_nets4 drop
    }
}
"""


def test_the_walk_gives_the_verdicts_of_the_contract_rule(nft):
    from tests5.core.fw._verdict import Packet, verdict
    nft.load(NAT_ONLY)
    t = nft.table(GUARD)
    assert verdict(t, Packet("10.8.1.2", 22, "awg0")) == "accept"
    assert verdict(t, Packet("10.8.1.7", 2222, "awg0")) == "accept"
    assert verdict(t, Packet("10.8.1.50", 2222, "awg0")) == "drop"
    assert verdict(t, Packet("10.8.1.50", 80, "awg0")) == "accept"
    assert verdict(t, Packet("2001:db8::5", 22, "eth0")) == "accept"


def test_the_walk_sees_a_wrong_order(nft):
    """Правило отказа раньше списка — туннельный адрес списка не пускают: проход это видит."""
    from tests5.core.fw._verdict import Packet, verdict
    nft.load(NAT_ONLY.replace("        tcp dport { 2222, 22 } ip saddr @tunnel_ssh4 accept\n", "")
             .replace("@tunnel_nets4 drop\n", "@tunnel_nets4 drop\n        tcp dport { 2222, 22 } ip saddr "
                                               "@tunnel_ssh4 accept\n"))
    assert verdict(nft.table(GUARD), Packet("10.8.1.7", 2222, "awg0")) == "drop"
