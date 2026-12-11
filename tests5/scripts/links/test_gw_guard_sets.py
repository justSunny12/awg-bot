"""Таблица защиты шлюза по договору: наборы с динамикой, вход по SSH из туннеля и снаружи для обоих семейств.

Наборы, которые держит агент (`ssh_allow4`, `tunnel_ssh4`, `server4`, `lan4`, `lan6`), ставит в таблицу скрипт
обвязки. Набора нет — сверка агента видит «набора нет» и перевыставляет обвязку целиком (перезапуск линка, полный
прогон скрипта) каждые несколько минут, даже при выключенном фильтре. Сторож ниже сверяет перечень договора с
шаблоном скрипта, чтобы расхождение ловилось здесь, а не на хосте.

Цена ошибки в другую сторону: переход в `ssh_in` при выключенном фильтре закрыл бы порт снаружи всем, кроме
локальной сети; `lan6` без локальных диапазонов или без префикса сегмента запер бы администратора, входящего по
IPv6 из локальной сети; пересекающиеся префиксы в `lan6` — nft не примет таблицу, и обвязки не будет вовсе;
многопутевой маршрут, принятый за сегмент, открыл бы чужую сеть; сеть, лишь содержащая подсеть туннеля, в
`tunnel_ssh4` открыла бы sshd всему туннелю; набор без интервалов не примет подсеть, которую кладёт агент.

Настоящий `routing-gw-setup.sh --apply` под подставными программами (`tests5/kit/shkit.py`), таблица — через
подставное ядро nft и проход пакета по цепочкам (`tests5/core/fw`), помощники — кусками скрипта под sh.
"""
from __future__ import annotations

import ipaddress
import re
import subprocess
from typing import get_args

import pytest

from awgbot.core.fw.model import GwDynSet
from tests5.core.fw._verdict import Packet, verdict
from tests5.kit.shell import SH
from tests5.scripts.links._gw_setup_common import ROUTES6, SCRIPT, guard_model, guard_render, guard_template_sets

pytestmark = pytest.mark.unit

LOCAL6 = {"fe80::/10", "fc00::/7"}
DYN = set(get_args(GwDynSet))


def _fn(name: str) -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index(f"\n{name}() {{") + 1
    return text[start:text.index("\n}\n", start) + 3]


def _run(prog: str) -> list[str]:
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    return [x for x in r.stdout.split("\n") if x]


def _lan6(routes: str, oneline: str | None = None) -> set[str]:
    """`lan_ipv6` скрипта над подставным `ip`: строкой (`-o`) — `oneline`, иначе — `routes` (как печатает ядро
    без `-o`); ответ — элементы набора."""
    fake = 'ip() { if [ "$1" = -o ]; then printf \'%s\' "$ONE"; else printf \'%s\' "$MULTI"; fi; }\n'
    one = routes if oneline is None else oneline
    out = _run(f"MULTI='{routes}'\nONE='{one}'\n" + fake + _fn("lan_ipv6") + "lan_ipv6 eth0\n")
    assert len(out) <= 1, out
    return {e.strip() for e in out[0].split(",")} if out else set()


def _inside(entries: tuple[str, ...], nets: str) -> list[str]:
    feed = "printf '%s\\n' " + " ".join(f"'{e}'" for e in entries)
    return _run(_fn("ipv4_inside") + f"{feed} | ipv4_inside '{nets}'\n")


# ── помощники ───────────────────────────────────────────────────────────────
def test_lan6_holds_the_segment_prefixes_and_always_the_local_ranges():
    got = _lan6(ROUTES6 + "fd00:1:2::/64 proto ra metric 100\n2001:DB8:9::/64 proto static\n")
    assert got == {"2001:db8:1::/64", "2001:db8:9::/64", *LOCAL6}


def test_lan6_without_ipv6_on_the_segment_is_the_local_ranges():
    assert _lan6("") == LOCAL6


def test_lan6_has_no_overlapping_prefixes_nft_would_refuse():
    got = _lan6("2001:db8:1::/64 proto ra\n2001:db8:1::/48 proto static\n2001:db8:1::/48 proto boot\n"
                "fe80::/64 proto kernel\nfd12::/48 proto ra\n")
    assert got == {"2001:db8:1::/48", *LOCAL6}
    nets = [ipaddress.ip_network(n) for n in got]
    assert not [(a, b) for a in nets for b in nets if a != b and a.overlaps(b)], got


def test_lan6_leaves_out_routes_via_multicast_and_lines_out_of_shape():
    got = _lan6("2001:db8:7::/64 via fe80::1 proto static\nff00::/8 table local\nmulticast ff00::/8 proto kernel\n"
                "::ffff:192.0.2.1/128 proto static\nunreachable 2001:db8:5::/64\n2001:db8:6::/64;x proto ra\n"
                "1:2:3:4:5:6:7:8:9/64 proto ra\n")
    assert got == LOCAL6


def test_a_multipath_route_is_not_taken_for_the_segment():
    """Многопутевой маршрут без `-o` — строка префикса без `via`, узлы — следующими строками; строкой — узлы рядом."""
    multi = ("2001:db8:8::/64 proto static metric 1024 pref medium\n"
             "\tnexthop via fe80::1 dev eth0 weight 1\n\tnexthop via fe80::2 dev eth0 weight 1\n")
    one = ("2001:db8:8::/64 proto static metric 1024 pref medium \\\tnexthop via fe80::1 dev eth0 weight 1 "
           "\\\tnexthop via fe80::2 dev eth0 weight 1\n")
    assert _lan6(ROUTES6 + multi, ROUTES6 + one) == {"2001:db8:1::/64", *LOCAL6}


def test_tunnel_entries_are_only_those_wholly_inside_the_tunnel():
    """Сеть, лишь содержащая подсеть туннеля, — не туннельная, и при битах хоста в записи (`10.8.1.0/16`)."""
    got = _inside(("10.8.1.7", "10.0.0.0/8", "10.8.1.0/25", "203.0.113.0/24", "10.99.99.1", "10.8.0.0/16",
                   "10.8.1.0/16", "10.99.99.0/24", "10.8.1.0/24", ""),
                  "10.8.1.0/24 10.99.99.0/30")
    assert got == ["10.8.1.7", "10.8.1.0/25", "10.99.99.1", "10.8.1.0/24"]


def test_without_a_link_subnet_only_the_user_subnet_counts():
    assert _inside(("10.8.1.7", "10.99.99.1"), "10.8.1.0/24 ") == ["10.8.1.7"]


# ── таблица целиком ─────────────────────────────────────────────────────────
def _sets(guard: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for name, body in re.findall(r"^    set (\w+) \{\n(.*?)^    \}", guard, re.M | re.S):
        m = re.search(r"elements = \{ (.*) \}", body)
        out[name] = {e.strip() for e in m.group(1).split(",")} if m else set()
    return out


def _chain(guard: str, name: str) -> list[str]:
    body = re.search(rf"^    chain {name} \{{\n(.*?)^    \}}", guard, re.M | re.S)
    assert body, f"нет цепочки {name}"
    return [ln.strip() for ln in body.group(1).splitlines() if ln.strip()]


def test_the_table_carries_every_set_the_agent_keeps(tmp_path):
    sets = _sets(guard_render(tmp_path, "1"))
    assert DYN <= set(sets), sorted(DYN - set(sets))
    assert sets["tunnel_ssh4"] == {"10.8.1.7", "10.8.1.9"}, "туннельные записи списка — не те"
    assert sets["lan6"] == {"2001:db8:1::/64", *LOCAL6}
    assert sets["ssh_allow4"] == {"203.0.113.0/24", "10.8.1.7", "10.8.1.9"}


@pytest.mark.parametrize("ssh_filter", ["1", "0"])
def test_nft_takes_the_table_and_every_agent_set_takes_a_subnet(tmp_path, ssh_filter):
    """Подставное ядро принимает таблицу (тип, семейство, пересечения, ссылки); каждый набор агента — с интервалами:
    агент кладёт схлопнутые сети (два соседних адреса сервера — уже подсеть), без интервалов ядро отказало бы
    каждый такт."""
    table = guard_model(guard_render(tmp_path, ssh_filter))
    flat = {name: s for name, s in table["sets"].items() if "interval" not in s["flags"]}
    assert not DYN & set(flat), f"наборы агента без интервалов: {sorted(DYN & set(flat))}"


@pytest.mark.parametrize("ssh_filter", ["1", "0"])
def test_tunnel_entries_of_the_list_reach_sshd_from_the_tunnel_at_any_filter(tmp_path, ssh_filter):
    guard = guard_render(tmp_path, ssh_filter)
    rules = _chain(guard, "tunnel_in")
    want = "ip saddr @tunnel_ssh4 tcp dport 2222 accept"
    assert want in rules and rules.index(want) < rules.index("drop"), rules
    table = guard_model(guard)
    assert verdict(table, Packet("10.8.1.7", 2222, iif="awglink")) == "accept"
    assert verdict(table, Packet("10.8.1.9", 2222, iif="awglink")) == "accept", "адрес имени списка не пущен"
    assert verdict(table, Packet("10.99.99.1", 2222, iif="awglink")) == "accept", "сервер по линку потерял SSH"
    assert verdict(table, Packet("10.8.1.8", 2222, iif="awglink")) == "drop", "чужой пользователь туннеля пущен"


def test_the_filter_on_sends_both_families_to_ssh_in_and_lan6_passes(tmp_path):
    guard = guard_render(tmp_path, "1")
    jumps = [r for r in _chain(guard, "input") if r.endswith("jump ssh_in")]
    assert jumps == ["tcp dport 2222 jump ssh_in"], f"переход не для обоих семейств: {jumps}"
    rules = _chain(guard, "ssh_in")
    for keep in ("ip saddr @lan4 accept", "ip6 saddr @lan6 accept", "ip saddr @server4 accept",
                 "ip saddr @peer_nets4 accept", "ip saddr @ssh_allow4 accept"):
        assert keep in rules and rules.index(keep) < rules.index("drop"), (keep, rules)
    assert not [r for r in rules if r.startswith("ip6 ") and r != "ip6 saddr @lan6 accept"], rules


@pytest.mark.parametrize("src, port, want", [
    ("2001:db8:1::5", 2222, "accept"),        # префикс сегмента
    ("fe80::1", 2222, "accept"),
    ("fd00::5", 2222, "accept"),              # ULA
    ("2001:db8:99::1", 2222, "drop"),         # прочий IPv6 снаружи на sshd
    ("2001:db8:99::1", 443, "accept"),        # другой порт фильтр не трогает
    ("192.168.1.20", 2222, "accept"),         # локальная сеть IPv4
    ("203.0.113.10", 2222, "accept"),         # сервер и список
    ("198.51.100.7", 2222, "drop"),
])
def test_what_the_filter_on_does_with_a_new_connection_from_outside(tmp_path, src, port, want):
    assert verdict(guard_model(guard_render(tmp_path, "1")), Packet(src, port)) == want


def test_the_filter_off_leaves_the_port_open_from_outside(tmp_path):
    guard = guard_render(tmp_path, "0")
    assert not [r for r in _chain(guard, "input") if "ssh_in" in r], "переход при выключенном фильтре"
    assert DYN <= set(_sets(guard)), "при выключенном фильтре наборов агента нет"
    table = guard_model(guard)
    for src in ("2001:db8:99::1", "198.51.100.7"):
        assert verdict(table, Packet(src, 2222)) == "accept", src


# ── сторож договора ─────────────────────────────────────────────────────────
def test_every_dynamic_set_of_the_contract_is_in_the_script_template():
    have = guard_template_sets()
    assert DYN <= have, f"наборы договора без места в шаблоне таблицы: {sorted(DYN - have)}"


def test_the_guard_notices_a_set_dropped_from_the_template():
    text = SCRIPT.read_text(encoding="utf-8")
    cut = re.sub(r"    set lan6 \{\n.*?\n    \}\n", "", text, count=1, flags=re.S)
    assert cut != text
    assert "lan6" not in guard_template_sets(cut)
