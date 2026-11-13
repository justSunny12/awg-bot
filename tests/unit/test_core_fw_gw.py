"""core: сторона шлюза группы `fw` (`core/fw/gw/`) — таблица защиты
`inet awg_gw_guard` и таблица локальной сети `inet awg_lan` со слов ядра,
чужая цепочка `ip filter FORWARD`, наборы с динамикой (`ssh_allow4`,
`server4`) и локальное состояние файервола `/etc/awg-gw/firewall.env`; провод
и фасад агента `infra/gwguard` поверх них.

Хост — подставной (`FakeHost`), ядро таблицы защиты — `_GuardKernel` ниже:
`nft -j list table` печатает наборы как настоящий (адрес /32 — без маски,
подсеть — `prefix`), `nft -f -` принимает только `flush set` и `add element`
наших наборов (иное — ошибка теста, как отказ настоящего nft).

Цена ошибки:
- разбор таблицы ошибся — проверки монитора («цепочки», «маскарад в аплинк»,
  «маскарад пользователей», «порт SSH») зеленеют на сломанной обвязке или
  краснеют на целой, а тик перезапускает юнит обвязки без нужды;
- тот же состав набора перезаливается — каждый тик рвёт `nft -f` и пишет в
  журнал; пересечения не схлопнуты — nft отвергает транзакцию («conflicting
  intervals»), и SSH снаружи пускает прошлый список;
- core правит набор генератора (`tunnel_nets4`, `admin4`) — доверенные из
  туннеля расходятся с бандлом сервера до перезапуска юнита;
- в `firewall.env` пролезло значение не по форме — файл исполняет sh
  (`. firewall.env`), это исполнение от root; чужие строки файла теряются при
  записи; тот же текст переписывается — лишние записи на карту памяти;
- политика чужого FORWARD прочитана неверно — ложная красная «чужой
  файервол режет пересылку» или молчание, когда транзит пользователей перекрыт.
"""
from __future__ import annotations

import json
import re

import pytest

from awgbot.core.fw import api as fw_api
from awgbot.core.fw.gw import env as gwenv
from awgbot.core.fw.gw.env import ENV_KEYS, FW_ENV, HEAD, GwEnv, check_value
from awgbot.core.fw.gw.tables import GwTables, collapse, elem_str, norm_elem
from awgbot.core.fw.model import GW_ELEMS, GW_ENV_LINES, EnvLine, Forward, GwCount, GwPort, GwSet
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from tests.corekit import NFT_LOAD, FakeHost, File, core_over

pytestmark = pytest.mark.unit

GUARD_LIST = ("nft", "-j", "list", "table", "inet", "awg_gw_guard")
LAN_LIST = ("nft", "-j", "-t", "list", "table", "inet", "awg_lan")
FWD_LIST = ("nft", "-j", "list", "chain", "ip", "filter", "FORWARD")
IPT_FWD = ("iptables", "-w", "2", "-S", "FORWARD")
NO_TABLE = Done(1, "", "Error: No such file or directory\nlist table inet awg_gw_guard\n")


def _doc(items):
    return json.dumps({"nftables": [{"metainfo": {"json_schema_version": 1}}, *items]})


def _m(left, right):
    return {"match": {"op": "==", "left": left, "right": right}}


def _ip(field):
    return {"payload": {"protocol": "ip", "field": field}}


def _tcp_dport():
    return {"payload": {"protocol": "tcp", "field": "dport"}}


def _oif():
    return {"meta": {"key": "oifname"}}


# ── ядро таблицы защиты за подставным хостом ─────────────────────────────────

class _GuardKernel:
    """Таблица `inet awg_gw_guard` в памяти: наборы (имя → множество строк),
    цепочки; `present=False` — таблицы нет (код 1, как у настоящего).
    `load_fail` — ответ на `nft -f -` вместо принятия. `loads` — тексты,
    принятые `nft -f -`."""

    _FLUSH = re.compile(r"flush set inet awg_gw_guard ([a-z0-9_]+)")
    _ADD = re.compile(r"add element inet awg_gw_guard ([a-z0-9_]+) \{ (.+) \}")

    def __init__(self, host, sets=None, *, chains=("input", "tunnel_in", "forward", "postrouting"), present=True):
        self.sets = {k: set(v) for k, v in (sets if sets is not None else
                                             {"ssh_allow4": set(), "server4": set(), "tunnel_nets4": {"10.9.1.0/24"}}).items()}
        self.chains = tuple(chains)
        self.present = present
        self.load_fail: Done | None = None
        self.loads: list[str] = []
        host.on(GUARD_LIST, self.nft_list)
        host.on(NFT_LOAD, self.nft_load)

    @staticmethod
    def _elem(e):
        """Как печатает nft: адрес /32 — строкой без маски, подсеть — prefix."""
        if "/" in e and not e.endswith("/32"):
            addr, ln = e.split("/")
            return {"prefix": {"addr": addr, "len": int(ln)}}
        return e.removesuffix("/32")

    def nft_list(self, argv, stdin):
        if not self.present:
            return NO_TABLE
        items = [{"table": {"family": "inet", "name": "awg_gw_guard", "handle": 3}}]
        for name, members in self.sets.items():
            item = {"family": "inet", "table": "awg_gw_guard", "name": name, "type": "ipv4_addr",
                    "flags": ["interval"]}
            if members:
                item["elem"] = [self._elem(e) for e in sorted(members)]
            items.append({"set": item})
        for c in self.chains:
            items.append({"chain": {"family": "inet", "table": "awg_gw_guard", "name": c}})
        return Done(0, _doc(items), "")

    def nft_load(self, argv, stdin):
        text = (stdin or b"").decode("ascii")
        if self.load_fail is not None:
            return self.load_fail
        staged = {k: set(v) for k, v in self.sets.items()}
        for line in text.splitlines():
            if m := self._FLUSH.fullmatch(line):
                assert m.group(1) in staged, f"flush несуществующего набора — nft отверг бы: {line!r}"
                staged[m.group(1)] = set()
            elif m := self._ADD.fullmatch(line):
                staged[m.group(1)] |= {x.strip() for x in m.group(2).split(",")}
            else:
                raise AssertionError(f"строка, которой nft набору не ждал: {line!r}")
        self.sets = staged
        self.loads.append(text)
        return Done(0, "", "")


def _loads(host):
    return [e for e in host.events if e.kind == "run" and e.argv[:2] == ("nft", "-f")]


# ── разбор таблицы защиты ────────────────────────────────────────────────────

RICH = [
    {"table": {"family": "inet", "name": "awg_gw_guard"}},
    {"set": {"name": "tunnel_nets4", "elem": [{"prefix": {"addr": "10.9.1.0", "len": 24}},
                                              {"prefix": {"addr": "10.99.99.0", "len": 30}}]}},
    {"set": {"name": "admin4", "elem": ["10.9.1.3", {"elem": {"val": "10.9.1.2", "timeout": 0}}, {"val": "10.9.1.4"}]}},
    {"set": {"name": "server4"}},
    {"chain": {"name": "input"}}, {"chain": {"name": "tunnel_in"}}, {"chain": {"name": "postrouting"}},
    {"rule": {"chain": "postrouting", "expr": [_m(_ip("saddr"), "@tunnel_nets4"), _m(_oif(), "end0"),
                                               {"masquerade": None}]}},
    {"rule": {"chain": "postrouting", "expr": [_m(_oif(), "awg0"), {"masquerade": None}]}},
    # имя интерфейса не по форме — в ответ не идёт (уходило бы аргументом команд)
    {"rule": {"chain": "postrouting", "expr": [_m(_oif(), "eth0;reboot"), {"masquerade": None}]}},
    {"rule": {"chain": "postrouting", "expr": [_m(_oif(), "x" * 20), {"masquerade": None}]}},
    # маскарад соседей к роутеру и его испорченный двойник (адрес не IPv4)
    {"rule": {"chain": "postrouting", "expr": [_m({"meta": {"key": "iifname"}}, "awglink"),
                                               _m(_ip("saddr"), "@peer_nets4"), _m(_ip("daddr"), "192.168.1.1"),
                                               {"masquerade": None}]}},
    {"rule": {"chain": "postrouting", "expr": [_m(_ip("saddr"), "@peer_nets4"), _m(_ip("daddr"), "192.168.1.0/24"),
                                               {"masquerade": None}]}},
    # daddr у правила без маскарада — не маскарад соседей
    {"rule": {"chain": "forward", "expr": [_m(_ip("saddr"), "@peer_nets4"), _m(_ip("daddr"), "192.168.1.9"),
                                           {"accept": None}]}},
    # oifname у правила без маскарада — не маскарад
    {"rule": {"chain": "forward", "expr": [_m(_oif(), "awglink"), {"accept": None}]}},
    # порты SSH: переход на ssh_in и правило для сервера по линку
    {"rule": {"chain": "input", "expr": [_m(_tcp_dport(), 2222), {"jump": {"target": "ssh_in"}}]}},
    {"rule": {"chain": "tunnel_in", "expr": [_m(_ip("saddr"), "10.99.99.1"), _m(_tcp_dport(), 22),
                                             {"accept": None}]}},
    # udp dport и порт строкой — не SSH
    {"rule": {"chain": "tunnel_in", "expr": [_m({"payload": {"protocol": "udp", "field": "dport"}}, 53),
                                             {"accept": None}]}},
]


def test_the_guard_table_is_read_into_sets_chains_masquerade_and_ssh_ports():
    """Один `nft -j list table` даёт всё, что смотрят проверки монитора:
    состав наборов в любом виде элемента (prefix, val, elem), цепочки, куда
    стоит маскарад, к какому роутеру маскарад соседей и какой порт держат
    правила про SSH по цепочкам."""
    host = FakeHost()
    host.on(GUARD_LIST, Done(0, _doc(RICH), ""))
    t = GwTables(host).table()
    assert t.present is True
    assert t.sets == (GwSet("tunnel_nets4", ("10.9.1.0/24", "10.99.99.0/30")),
                      GwSet("admin4", ("10.9.1.2", "10.9.1.3", "10.9.1.4")),
                      GwSet("server4", ())), t.sets
    assert t.chains == ("input", "tunnel_in", "postrouting"), t.chains
    assert t.masq_ifaces == ("awg0", "end0"), f"маскарад: только oifname правил с masquerade, по форме — {t.masq_ifaces}"
    assert t.router_masq == ("192.168.1.1",), f"маскарад соседей: только адрес роутера IPv4 — {t.router_masq}"
    assert t.ssh_ports == (GwPort("input", 2222), GwPort("tunnel_in", 22)), t.ssh_ports
    assert host.commands() == [GUARD_LIST], "таблица читается одной командой"


def test_without_the_router_rule_there_is_no_router_masquerade():
    """Маскарад пользователей (без `@peer_nets4`) — не маскарад соседей: иначе
    рецепт роутера считался бы ненужным, а соседи остались бы без ответа."""
    host = FakeHost()
    doc = [{"rule": {"chain": "postrouting", "expr": [_m(_ip("saddr"), "@tunnel_nets4"), _m(_ip("daddr"), "192.168.1.1"),
                                                      {"masquerade": None}]}}]
    host.on(GUARD_LIST, Done(0, _doc(doc), ""))
    assert GwTables(host).table().router_masq == ()


def test_an_absent_guard_table_is_a_fact_not_a_failure():
    """Обвязка снята (`--rollback`) или не развёрнута: nft отвечает кодом 1 —
    это ответ «таблицы нет» (проверка «обвязка» красная), а не отказ core."""
    host = FakeHost()
    host.on(GUARD_LIST, NO_TABLE)
    t = GwTables(host).table()
    assert (t.present, t.sets, t.chains, t.masq_ifaces, t.router_masq, t.ssh_ports) == (False, (), (), (), (), ())


def test_an_empty_guard_table_is_present_with_nothing_in_it():
    host = FakeHost()
    host.on(GUARD_LIST, Done(0, _doc([{"table": {"family": "inet", "name": "awg_gw_guard"}}]), ""))
    t = GwTables(host).table()
    assert t.present is True and t.sets == () and t.chains == ()


@pytest.mark.parametrize("answer, name, why", [
    (Done(0, "Error: not json", ""), "failed", "output"),
    (ApiError("unavailable", {"cmd": "nft"}), "unavailable", None),
    (ApiError("failed", {"cmd": "nft", "why": "timeout", "tail": ""}), "failed", "timeout"),
    (Done(2, "", "Error: Operation not permitted"), "failed", None),
], ids=["not-json", "no-nft", "timeout", "code-2"])
def test_an_unreadable_guard_table_is_a_refusal_not_an_absent_table(answer, name, why):
    """Ответ не JSON, nft нет, завис или отказал иначе, чем «нет таблицы», —
    отказ: принять это за «таблицы нет» значило бы зря перезапустить юнит
    обвязки на тике."""
    host = FakeHost()
    host.on(GUARD_LIST, answer)
    with pytest.raises(ApiError) as ei:
        GwTables(host).table()
    assert ei.value.name == name, ei.value.data
    if why is not None:
        assert ei.value.data.get("why") == why, ei.value.data


def test_elements_print_in_one_form():
    assert elem_str({"prefix": {"addr": "10.0.0.0", "len": 8}}) == "10.0.0.0/8"
    assert elem_str({"elem": {"val": "1.2.3.4"}}) == "1.2.3.4"
    assert elem_str({"elem": "1.2.3.5"}) == "1.2.3.5"
    assert elem_str({"val": 22}) == "22" and elem_str(443) == "443"
    assert elem_str({"range": ["1.1.1.1", "1.1.1.9"]}) == "", "незнакомый вид — пусто, не мусор в составе"
    assert norm_elem("203.0.113.7/32") == "203.0.113.7" and norm_elem("10.0.0.5/24") == "10.0.0.0/24"
    assert norm_elem("2001:db8::1/128") == "2001:db8::1" and norm_elem("home.example.org") == "home.example.org"


# ── таблица локальной сети ───────────────────────────────────────────────────

def test_the_lan_table_is_read_tersely_with_the_first_counter_of_each_chain():
    """Терсный ответ (`-t`): набор `lan_vpn4` растёт без конца, выгружать его
    каждые три минуты ради двух счётчиков незачем. «Наружу» — первое правило
    со счётчиком в prerouting, «DNS с роутера» — в input; правила без
    счётчика и следующие счётчики той же цепочки не в счёт."""
    host = FakeHost()
    doc = [
        {"set": {"name": "lan_vpn4"}}, {"set": {"name": "lan_vpn_nets4", "elem": ["1.1.1.0/24", "8.8.8.8"]}},
        {"chain": {"name": "prerouting"}}, {"chain": {"name": "input"}},
        {"rule": {"chain": "prerouting", "expr": [{"match": {}}, {"accept": None}]}},
        {"rule": {"chain": "prerouting", "expr": [{"match": {}}, {"counter": {"packets": 777, "bytes": 1}}]}},
        {"rule": {"chain": "prerouting", "expr": [{"counter": {"packets": 5, "bytes": 1}}]}},
        {"rule": {"chain": "input", "expr": [{"counter": {"packets": 42, "bytes": 1}}]}},
    ]
    host.on(LAN_LIST, Done(0, _doc(doc), ""))
    t = GwTables(host).lan_table()
    assert t.present is True
    assert t.sets == (GwCount("lan_vpn4", 0), GwCount("lan_vpn_nets4", 2)), t.sets
    assert t.chains == ("prerouting", "input")
    assert (t.lan_pkts, t.dns_pkts) == (777, 42), "первый счётчик цепочки, не последний"
    assert host.commands() == [LAN_LIST], "терсный список — с -t"


def test_a_lan_table_without_counters_counts_zero_and_an_absent_one_is_not_present():
    host = FakeHost()
    host.on(LAN_LIST, Done(0, _doc([{"chain": {"name": "prerouting"}}]), ""))
    t = GwTables(host).lan_table()
    assert t.present is True and (t.lan_pkts, t.dns_pkts) == (0, 0)
    host.on(LAN_LIST, Done(1, "", "Error: No such file or directory"))
    t = GwTables(host).lan_table()
    assert (t.present, t.sets, t.chains, t.lan_pkts, t.dns_pkts) == (False, (), (), 0, 0)


# ── чужая цепочка FORWARD ────────────────────────────────────────────────────

def _fwd(policy=None, *, chain=True):
    if not chain:
        return Done(1, "", "Error: No such file or directory")
    item = {"family": "ip", "table": "filter", "name": "FORWARD", "type": "filter", "hook": "forward"}
    if policy is not None:
        item["policy"] = policy
    return Done(0, _doc([{"chain": item}]), "")


IPT_OURS = ("-P FORWARD DROP\n"
            "-A FORWARD -o awglink -j ACCEPT\n"
            "-A FORWARD -i awglink -m comment --comment awg-bot -j ACCEPT\n"
            '-A FORWARD -i awg0 -m comment --comment "awg-bot" -j ACCEPT\n'
            "-A FORWARD -j ufw-user-forward\n"
            "-A FORWARD -i br0 ! -o br0 -j ACCEPT\n"
            "-A FORWARD -i eth0 -m comment --comment docker -j ACCEPT\n"
            "-A FORWARD -o eth0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT\n")


def test_forward_reads_the_foreign_policy_and_only_our_accepts():
    """Чужой DROP на FORWARD перекрывает транзит, если наших разрешений линку
    там нет. Наши — без условий, с меткой `awg-bot` или без метки (прежние
    выпуски); правила с условиями и чужими метками — чужие."""
    host = FakeHost()
    host.on(FWD_LIST, _fwd("drop"))
    host.on(IPT_FWD, Done(0, IPT_OURS, ""))
    f = GwTables(host).forward()
    assert f == Forward("drop", ("i:awg0", "i:awglink", "o:awglink")), f
    assert host.commands() == [FWD_LIST, IPT_FWD]


def test_a_chain_without_a_policy_word_accepts_and_no_chain_is_none():
    host = FakeHost()
    host.on(FWD_LIST, _fwd(None))
    assert GwTables(host).forward().policy == "accept", "цепочка без слова политики — accept, как у ядра"
    host.on(FWD_LIST, _fwd("accept"))
    assert GwTables(host).forward().policy == "accept"
    host.on(FWD_LIST, _fwd(chain=False))
    assert GwTables(host).forward().policy is None, "нет чужой цепочки — нечего и проверять"


@pytest.mark.parametrize("answer", [
    ApiError("unavailable", {"cmd": "iptables"}),
    Done(1, "", "iptables v1.8.10 (nf_tables): table `filter' is incompatible, use 'nft' tool."),
], ids=["no-iptables", "refused"])
def test_without_iptables_or_with_a_refusing_one_there_are_no_accepts_and_the_policy_stays(answer):
    """iptables нет или он отказал по существу — разрешений «нет», политика при
    этом прочитана: проверка остаётся красной при чужом DROP, а не падает."""
    host = FakeHost()
    host.on(FWD_LIST, _fwd("drop"))
    host.on(IPT_FWD, answer)
    assert GwTables(host).forward() == Forward("drop", ())


@pytest.mark.parametrize("answer", [
    Done(4, "", "Another app is currently holding the xtables lock. Stopped waiting after 2s."),
    Done(1, "", "Another app is currently holding the xtables lock; still 1s 0us time ahead to have a chance to grab the lock..."),
], ids=["code-4", "words"])
def test_a_held_xtables_lock_is_busy_not_an_empty_chain(answer):
    """Замок xtables занят (докер, ufw, соседний прогон обвязки) — цепочка не
    прочиталась, и это «занято», а не «наших разрешений нет»: иначе при чужом
    DROP панель шлюза краснела бы ложной тревогой «транзит перекрыт» на каждой
    чужой правке iptables."""
    host = FakeHost()
    host.on(FWD_LIST, _fwd("drop"))
    host.on(IPT_FWD, answer)
    with pytest.raises(ApiError) as ei:
        GwTables(host).forward()
    assert (ei.value.name, ei.value.data) == ("busy", {"why": "xtables"}), (ei.value.name, ei.value.data)


def test_a_stuck_iptables_is_raised_not_read_as_no_accepts():
    """iptables завис и снят по сроку — отказ наружу, а не пустой список
    разрешений: «не узнать» красной проверки не даёт."""
    host = FakeHost()
    host.on(FWD_LIST, _fwd("drop"))
    host.on(IPT_FWD, ApiError("failed", {"cmd": "iptables", "why": "timeout", "tail": ""}))
    with pytest.raises(ApiError) as ei:
        GwTables(host).forward()
    assert ei.value.name == "failed" and ei.value.data.get("why") == "timeout", ei.value.data


def test_the_xtables_lock_is_waited_less_than_the_program_deadline():
    """`iptables -w 2`: ожидание замка короче срока программы — занятый замок
    приходит словом «занят», а не снятием программы по сроку (без числа
    `-w` ждёт бесконечно, и срок core обрывал бы его)."""
    host = FakeHost()
    host.on(FWD_LIST, _fwd("drop"))
    host.on(IPT_FWD, Done(0, IPT_OURS, ""))
    GwTables(host).forward()
    ev = next(e for e in host.events if e.argv[:1] == ("iptables",))
    assert ev.argv[:3] == ("iptables", "-w", "2"), ev.argv
    assert 2 < ev.timeout, f"срок программы {ev.timeout} с не длиннее ожидания замка"


# ── наборы с динамикой ───────────────────────────────────────────────────────

def test_the_same_set_in_another_spelling_touches_nothing():
    """nft печатает адрес /32 без маски, а подсеть с ней: тот же состав,
    названный иначе (с /32, с битами хоста, в другом порядке), — ни одной
    записи в ядро."""
    host = FakeHost()
    k = _GuardKernel(host, {"ssh_allow4": {"203.0.113.7", "198.51.100.0/24"}, "server4": set()})
    assert GwTables(host).set_put("ssh_allow4", ("198.51.100.9/24", "203.0.113.7/32")) is False
    assert GwTables(host).set_put("server4", ()) is False
    assert _loads(host) == [] and k.loads == [], host.commands()


def test_another_set_goes_in_one_transaction_flush_then_add():
    host = FakeHost()
    k = _GuardKernel(host, {"ssh_allow4": {"203.0.113.7"}, "server4": set()})
    assert GwTables(host).set_put("ssh_allow4", ("198.51.100.4", "203.0.113.7")) is True
    loads = _loads(host)
    assert len(loads) == 1, "одна транзакция, а не команда на элемент"
    assert loads[0].stdin == (b"flush set inet awg_gw_guard ssh_allow4\n"
                              b"add element inet awg_gw_guard ssh_allow4 { 198.51.100.4, 203.0.113.7 }\n"), loads[0].stdin
    assert k.sets["ssh_allow4"] == {"198.51.100.4", "203.0.113.7"}
    host.events.clear()
    assert GwTables(host).set_put("ssh_allow4", ("203.0.113.7", "198.51.100.4")) is False, "повтор перезалил набор"
    assert _loads(host) == []


def test_overlaps_are_collapsed_and_names_are_left_out():
    """nft отвергает пересекающиеся и смежные интервалы в наборе с `flags
    interval`; имена (DynDNS) резолвит агент — в набор они не идут."""
    host = FakeHost()
    k = _GuardKernel(host)
    assert GwTables(host).set_put("ssh_allow4", ("10.0.0.0/25", "10.0.0.128/25", "10.0.0.7",
                                                 "home.dyn.example", "203.0.113.7")) is True
    assert k.sets["ssh_allow4"] == {"10.0.0.0/24", "203.0.113.7"}, k.sets
    assert "home.dyn.example" not in k.loads[-1]


def test_an_emptied_set_is_only_flushed():
    host = FakeHost()
    k = _GuardKernel(host, {"ssh_allow4": set(), "server4": {"203.0.113.10"}})
    assert GwTables(host).set_put("server4", ("only.names.example",)) is True
    assert k.loads == ["flush set inet awg_gw_guard server4\n"], "пустой состав — без пустого add element"
    assert k.sets["server4"] == set()


def test_collapse_keeps_v4_and_v6_apart_and_drops_names():
    assert collapse(["10.0.0.0/25", "10.0.0.128/25", "2001:db8::/33", "2001:db8:8000::/33", "x.example",
                     "203.0.113.7/32"]) == ["10.0.0.0/24", "203.0.113.7", "2001:db8::/32"]
    assert collapse([]) == [] and collapse(["only.names"]) == []


@pytest.mark.parametrize("name", ["tunnel_nets4", "admin4", "tg_nets4", "lan_vpn4"])
def test_a_set_of_the_generator_is_not_core_s_to_change(name):
    """Прочие наборы ставит генератор обвязки по бандлу сервера: правка мимо
    него разошлась бы с бандлом до перезапуска юнита."""
    host = FakeHost()
    _GuardKernel(host, {name: set(), "ssh_allow4": set()})
    with pytest.raises(ApiError) as ei:
        GwTables(host).set_put(name, ("10.9.1.0/24",))
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "name", "why": "unknown"})
    assert host.commands() == [], "отказ до ядра"


@pytest.mark.parametrize("name", ["Bad-Name", "1set", "ssh allow4", "", "a" * 32])
def test_a_set_name_out_of_shape_is_invalid_before_anything(name):
    host = FakeHost()
    _GuardKernel(host)
    with pytest.raises(ApiError) as ei:
        GwTables(host).set_put(name, ())
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "shape"), ei.value.data
    assert host.commands() == []


def test_without_the_table_or_the_set_the_put_is_absent_and_nothing_is_loaded():
    """Прежняя обвязка без набора `server4` или снятая обвязка: «нет» словом
    `absent` (фасад отвечает агенту «не менял»), ядро не тронуто."""
    host = FakeHost()
    k = _GuardKernel(host, {"ssh_allow4": set()})
    with pytest.raises(ApiError) as ei:
        GwTables(host).set_put("server4", ("203.0.113.10",))
    assert ei.value.data == {"path": "name", "why": "absent"}, ei.value.data
    k.present = False
    with pytest.raises(ApiError) as ei:
        GwTables(host).set_put("ssh_allow4", ("203.0.113.7",))
    assert ei.value.data == {"path": "name", "why": "absent"}, ei.value.data
    assert _loads(host) == []


def test_a_refused_load_is_failed_with_the_words_of_nft_and_the_set_stays():
    host = FakeHost()
    k = _GuardKernel(host, {"ssh_allow4": {"203.0.113.7"}, "server4": set()})
    k.load_fail = Done(1, "", "Error: conflicting intervals specified\n")
    with pytest.raises(ApiError) as ei:
        GwTables(host).set_put("ssh_allow4", ("198.51.100.4",))
    assert ei.value.name == "failed" and ei.value.data.get("why") == "load", ei.value.data
    assert ei.value.data.get("cmd") == "nft" and "conflicting intervals" in ei.value.data.get("tail", ""), ei.value.data
    assert k.sets["ssh_allow4"] == {"203.0.113.7"}, "прежний состав на месте"


# ── firewall.env ─────────────────────────────────────────────────────────────

def _env_host(text=None):
    """Хост с файлом `firewall.env` (текст) или без него (None)."""
    host = FakeHost()
    if text is not None:
        host.files[FW_ENV] = File(text.encode("utf-8"), 0o644)
    return host


def _text(host):
    return host.files[FW_ENV].data.decode("utf-8")


def test_the_env_is_read_line_by_line_and_a_missing_file_is_empty():
    host = _env_host('# руками\nADMIN_IPS_EXTRA="10.9.1.7"\nFOO="bar"\nBROKEN=no-quotes\nSSH_PORT=""\n')
    assert GwEnv(host).get() == (EnvLine("ADMIN_IPS_EXTRA", "10.9.1.7"), EnvLine("FOO", "bar"),
                                 EnvLine("SSH_PORT", ""))
    assert GwEnv(FakeHost()).get() == (), "файла нет — пусто, не отказ"


def test_a_failed_env_write_is_failed_with_the_errno_word_and_no_path(monkeypatch):
    """Текст ошибки ОС несёт путь временного файла — в данные отказа идёт
    только слово errno: его переводит человеку фасад агента."""
    host = _env_host()

    def full(path, data, *, mode=0o600):
        raise OSError(28, "No space left on device", "/etc/awg-gw/.firewall.env.7.tmp")
    monkeypatch.setattr(host, "write", full)
    with pytest.raises(ApiError) as ei:
        GwEnv(host).put((EnvLine("SSH_FILTER", "1"),))
    assert (ei.value.name, ei.value.data) == ("failed", {"why": "write", "os": "ENOSPC"}), ei.value


def test_a_put_writes_the_keys_in_order_and_keeps_foreign_lines():
    """Файл читает и юнит, и sh: ключи — в порядке перечня, после шапки;
    чужие строки (руками, прежние выпуски) — как были, после наших."""
    host = _env_host('# старый файл\nFOO="bar"\nSSH_ALLOW="203.0.113.7"\nADMIN_IPS_EXTRA="10.9.1.7"\n')
    assert GwEnv(host).put((EnvLine("SSH_FILTER", "1"), EnvLine("SSH_PORT", "2222"))) is True
    assert _text(host) == (HEAD + 'ADMIN_IPS_EXTRA="10.9.1.7"\nSSH_PORT="2222"\nSSH_FILTER="1"\n'
                                  'SSH_ALLOW="203.0.113.7"\nFOO="bar"\n'), _text(host)
    assert host.files[FW_ENV].mode == 0o644, "файл читает юнит и скрипт — 0644, как был"
    assert [e.kind for e in host.events] == ["mkdir", "write"] and host.events[0].path == "/etc/awg-gw"


def test_the_same_text_is_not_written_again():
    host = FakeHost()
    assert GwEnv(host).put((EnvLine("SSH_PORT", "22"),)) is True
    host.events.clear()
    assert GwEnv(host).put((EnvLine("SSH_PORT", " 22 "),)) is False, "то же значение — без записи"
    assert GwEnv(host).put(()) is False
    assert host.events == [], [e.kind for e in host.events]


def test_a_file_written_by_an_older_release_is_rewritten_once_into_the_canon():
    """Прежняя шапка или порядок — текст иной: одна запись, дальше тишина."""
    host = _env_host('SSH_PORT="22"\n')
    assert GwEnv(host).put((EnvLine("SSH_PORT", "22"),)) is True
    assert _text(host).startswith(HEAD)
    assert GwEnv(host).put((EnvLine("SSH_PORT", "22"),)) is False


def test_an_unknown_key_is_invalid_and_nothing_is_written():
    host = _env_host('SSH_PORT="22"\n')
    for key in ("NOPE", "PATH", "LINK_IF"):
        with pytest.raises(ApiError) as ei:
            GwEnv(host).put((EnvLine("SSH_FILTER", "1"), EnvLine(key, "1")))
        assert ei.value.data == {"path": f"lines.{key}", "why": "unknown"}, ei.value.data
    assert host.events == [] and _text(host) == 'SSH_PORT="22"\n'


@pytest.mark.parametrize("key, value", [
    ("SSH_PORT", "70000"), ("SSH_PORT", "0"), ("SSH_PORT", "22a"), ("SSH_PORT", "$(id)"),
    ("SSH_ALLOW", "2001:db8::1 ok; rm -rf /"), ("SSH_ALLOW", "12345"), ("SSH_ALLOW", "1.2.3.4.5"),
    ("SSH_ALLOW", "nodot"), ("SSH_ALLOW", "a.b`id`"),
    ("SSH_ALLOW_RESOLVED", "home.example.org"), ("ADMIN_IPS_EXTRA", "fe80::1%$(id)"),
    ("ADMIN_IPS_EXTRA", "fe80::1%eth0"), ("ADMIN_IPS_EXTRA", "not-an-ip"), ("ADMIN_IPS_EXTRA", '10.0.0.1"'),
])
def test_a_value_out_of_its_key_s_shape_is_invalid_and_the_file_stays(key, value):
    """Файл исполняет sh от root: значение не по форме — `invalid` с ключом в
    пути, на диск ничего; scope id v6 (`%…`) ipaddress пускает, а sh — нет."""
    host = _env_host('SSH_PORT="22"\n')
    with pytest.raises(ApiError) as ei:
        GwEnv(host).put((EnvLine("SSH_FILTER", "1"), EnvLine(key, value)))
    assert ei.value.data == {"path": f"lines.{key}", "why": "shape"}, ei.value.data
    assert host.events == [] and _text(host) == 'SSH_PORT="22"\n', "половина правки записана"


def test_values_are_normalised_by_their_key():
    """`SSH_FILTER` — только 1/0 (иное — выключен), пустой порт — «не знаю»,
    пробелы схлопнуты; имя в `SSH_ALLOW` допустимо (DynDNS)."""
    assert check_value("SSH_FILTER", "true") == "1" and check_value("SSH_FILTER", "True") == "1"
    assert check_value("SSH_FILTER", "yes") == "0" and check_value("SSH_FILTER", "") == "0"
    assert check_value("SSH_PORT", "") == "" and check_value("SSH_PORT", " 2222 ") == "2222"
    assert check_value("SSH_ALLOW", " home2.dyn.example   203.0.113.7/32 ") == "home2.dyn.example 203.0.113.7/32"
    assert check_value("ADMIN_IPS_EXTRA", "") == "" and check_value("ADMIN_IPS_EXTRA", "2001:db8::/64") == "2001:db8::/64"
    host = FakeHost()
    GwEnv(host).put((EnvLine("SSH_FILTER", "true"), EnvLine("SSH_PORT", "")))
    assert 'SSH_FILTER="1"\nSSH_PORT=""' not in _text(host) and 'SSH_PORT=""\nSSH_FILTER="1"\n' in _text(host), _text(host)


def test_the_head_and_the_keys_match_what_the_agent_knows():
    """Перечень ключей core и фасада агента — один: ключ, известный агенту и
    неизвестный core, отказывал бы на каждой записи."""
    from awgbot.infra import gwguard
    assert tuple(gwguard.ENV_KEYS) == ENV_KEYS
    assert gwguard.FW_ENV == FW_ENV == gwenv.FW_ENV


# ── сквозь провод ────────────────────────────────────────────────────────────

class _Wire:
    def __init__(self, root):
        self.host = FakeHost()
        self.kernel = _GuardKernel(self.host, {"ssh_allow4": {"203.0.113.7"}, "server4": set()})
        self.core = core_over(self.host, str(root))
        self.link = InProc(self.core.dispatcher, client="agent", part="agent", via="core")
        self.link.hello()
        self.api = remote(fw_api.Api, "fw", self.link)


@pytest.fixture
def wire(tmp_path):
    return _Wire(tmp_path / "desired")


def test_the_tables_and_the_set_go_over_the_wire(wire):
    t = wire.api.gw_table()
    assert t.present is True and GwSet("ssh_allow4", ("203.0.113.7",)) in t.sets, t
    assert wire.api.gw_set_put("ssh_allow4", ("203.0.113.7",)) is False
    assert wire.api.gw_set_put("ssh_allow4", ("198.51.100.4",)) is True
    assert wire.kernel.sets["ssh_allow4"] == {"198.51.100.4"}
    assert wire.api.gw_lan_table().present is True
    assert wire.api.gw_forward() == Forward(None, ())


def test_a_refusal_over_the_wire_keeps_its_word(wire):
    with pytest.raises(RemoteError) as ei:
        wire.api.gw_set_put("tunnel_nets4", ())
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "unknown"), ei.value.data
    wire.kernel.present = False
    with pytest.raises(RemoteError) as ei:
        wire.api.gw_set_put("ssh_allow4", ())
    assert ei.value.data.get("why") == "absent", ei.value.data


def test_elements_above_the_contract_are_invalid_before_the_kernel(wire):
    elems = [f"10.{i // 65536}.{i // 256 % 256}.{i % 256}" for i in range(GW_ELEMS + 1)]
    with pytest.raises(ValueError):
        wire.api.gw_set_put("ssh_allow4", tuple(elems))
    with pytest.raises(RemoteError) as ei:
        wire.link.call("fw.gw_set_put", {"name": "ssh_allow4", "elems": elems})
    assert (ei.value.name, ei.value.data.get("path")) == ("invalid", "$.elems"), ei.value.data
    assert wire.host.commands() == [], "отказ кодека до модуля"


def test_env_lines_above_the_contract_are_invalid_before_the_file(wire):
    lines = [{"key": "SSH_PORT", "value": "22"}] * (GW_ENV_LINES + 1)
    with pytest.raises(RemoteError) as ei:
        wire.link.call("fw.gw_env_put", {"lines": lines})
    assert (ei.value.name, ei.value.data.get("path")) == ("invalid", "$.lines"), ei.value.data
    assert FW_ENV not in wire.host.files and wire.host.events == []


def test_the_env_goes_over_the_wire(wire):
    assert wire.api.gw_env() == ()
    assert wire.api.gw_env_put((EnvLine("SSH_PORT", "2222"), EnvLine("SSH_FILTER", "1"))) is True
    assert wire.api.gw_env() == (EnvLine("SSH_PORT", "2222"), EnvLine("SSH_FILTER", "1"))
    assert wire.api.gw_env_put((EnvLine("SSH_PORT", "2222"),)) is False
    with pytest.raises(RemoteError) as ei:
        wire.api.gw_env_put((EnvLine("SSH_PORT", "x"),))
    assert ei.value.data == {"path": "lines.SSH_PORT", "why": "shape"}, ei.value.data


# ── фасад агента: через core ─────────────────────────────────────────────────

@pytest.fixture
def gw_core(core_inproc):
    """Core прежнего кода с таблицей защиты шлюза в ядре подставного хоста;
    подключена последней — `nft -f -` её."""
    core_inproc.gw = _GuardKernel(core_inproc.host, {"ssh_allow4": {"203.0.113.7", "198.51.100.0/24"},
                                                     "server4": set(), "lan4": {"192.168.1.0/24"}})
    return core_inproc


def test_the_facade_gives_the_agent_the_same_dictionary(gw_core):
    from awgbot.infra import gwguard
    gw_core.host.on(GUARD_LIST, Done(0, _doc(RICH), ""))
    info = gwguard.table_info()
    assert info == {"sets": {"tunnel_nets4": {"10.9.1.0/24", "10.99.99.0/30"},
                             "admin4": {"10.9.1.2", "10.9.1.3", "10.9.1.4"}, "server4": set()},
                    "chains": {"input", "tunnel_in", "postrouting"},
                    "masq_ifaces": {"end0", "awg0"}, "router_masq": {"192.168.1.1"},
                    "ssh_ports": {"input": 2222, "tunnel_in": 22}}, info
    assert "fw.gw_table" in gw_core.calls
    gw_core.gw.present = False
    gw_core.host.on(GUARD_LIST, gw_core.gw.nft_list)
    assert gwguard.table_info() is None, "таблицы нет — None, как прежде"


def test_the_facade_turns_an_unreadable_table_into_a_layer_error(gw_core):
    from awgbot.infra import gwguard
    gw_core.host.on(GUARD_LIST, Done(0, "not json", ""))
    with pytest.raises(gwguard.GwGuardError):
        gwguard.table_info()


def test_the_facade_reads_the_lan_table_and_the_forward_chain(gw_core):
    from awgbot.infra import gwguard
    gw_core.host.on(LAN_LIST, Done(0, _doc([{"set": {"name": "lan_vpn4"}}, {"chain": {"name": "input"}},
                                            {"rule": {"chain": "input", "expr": [{"counter": {"packets": 9}}]}}]), ""))
    assert gwguard.lan_table_info() == {"sets": {"lan_vpn4": 0}, "chains": {"input"}, "lan_pkts": 0, "dns_pkts": 9}
    gw_core.host.on(LAN_LIST, Done(1, "", "Error: No such file or directory"))
    assert gwguard.lan_table_info() is None
    gw_core.host.on(FWD_LIST, _fwd("drop"))
    gw_core.host.on(IPT_FWD, Done(0, IPT_OURS, ""))
    assert gwguard.iptables_forward_policy() == "drop"
    assert gwguard.forward_accepts() == {"i:awg0", "i:awglink", "o:awglink"}
    gw_core.host.on(FWD_LIST, ApiError("unavailable", {"cmd": "nft"}))
    assert gwguard.iptables_forward_policy() is None and gwguard.forward_accepts() is None, (
        "нечем прочитать — «не знаю», не исключение посреди тика")


def test_the_facade_set_sync_keeps_its_old_answers(gw_core):
    """Прежний состав — False без команд; иной — True одной транзакцией;
    таблицы нет — False молча (старая обвязка); отказ nft — `GwGuardError`
    со словами nft."""
    from awgbot.infra import gwguard
    assert gwguard.set_sync("ssh_allow4", {"203.0.113.7/32", "198.51.100.0/24"}) is False
    assert _loads(gw_core.host) == []
    assert gwguard.set_sync("ssh_allow4", {"203.0.113.7", "198.51.100.4"}) is True
    assert gw_core.gw.sets["ssh_allow4"] == {"198.51.100.4", "203.0.113.7"}
    assert gwguard.set_sync("server4", {"203.0.113.0/24", "203.0.113.7", "203.0.112.0/24"}) is True
    assert gw_core.gw.sets["server4"] == {"203.0.112.0/23"}, "пересечения схлопнуты до nft"
    gw_core.gw.load_fail = Done(1, "", "Error: Could not process rule: No space left on device\n")
    with pytest.raises(gwguard.GwGuardError, match="No space left on device"):
        gwguard.set_sync("server4", {"198.51.100.11"})
    gw_core.gw.present = False
    assert gwguard.set_sync("server4", {"198.51.100.11"}) is False, "таблицы нет — молча, как прежде"


def test_the_facade_keeps_the_lan_set_of_the_ssh_sync_in_step(gw_core, tmp_path, monkeypatch):
    """Сверка SSH на тике (`_ssh_sync_sets`) держит три набора: ssh_allow4,
    server4 и lan4 — подсети локального интерфейса (DHCP роутера сменил
    подсеть). lan4 не приведён — SSH из новой локальной подсети режется до
    перезапуска юнита, а в журнале каждый тик «наборы SSH не приведены»."""
    import logging
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra import gwguard
    from awgbot.infra.db import Database
    db = Database(tmp_path / "gw.db")
    db.init_schema()
    svc = GatewayServices(db)
    monkeypatch.setattr(gwguard, "server_host", lambda: "203.0.113.10")
    monkeypatch.setattr(gwguard, "lan_nets", lambda iface="": ["192.168.68.0/24"])
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    logging.getLogger().addHandler(handler)
    try:
        out = svc._ssh().sync_sets()
    finally:
        logging.getLogger().removeHandler(handler)
    warned = [r.getMessage() for r in records if "наборы SSH не приведены" in r.getMessage()]
    assert gw_core.gw.sets["server4"] == {"203.0.113.10"}
    assert gw_core.gw.sets["lan4"] == {"192.168.68.0/24"} and out["lan"] is True, (
        f"lan4 не приведён к подсети интерфейса: {gw_core.gw.sets['lan4']}; журнал: {warned}")
    assert warned == [], warned


def test_write_env_refuses_a_bad_value_before_core(gw_core):
    from awgbot.infra import gwguard
    for bad in ({"SSH_PORT": "70000"}, {"SSH_ALLOW": "a; rm -rf /"}, {"NOPE": "1"}, {"ADMIN_IPS_EXTRA": "fe80::1%$(id)"}):
        with pytest.raises(ValueError):
            gwguard.write_env(**bad)
    assert "fw.gw_env_put" not in gw_core.calls, gw_core.calls
    assert FW_ENV not in gw_core.host.files


def test_write_env_lands_in_the_host_file_and_read_env_sees_it(gw_core):
    from awgbot.infra import gwguard
    gw_core.host.files[FW_ENV] = File(b'# old\nADMIN_IPS_EXTRA="10.9.1.7"\nFOO="bar"\n', 0o644)
    got = gwguard.write_env(SSH_PORT="2222", SSH_FILTER="true", SSH_ALLOW="home2.dyn.example 203.0.113.7/32")
    text = gw_core.host.files[FW_ENV].data.decode("utf-8")
    assert text.startswith("# awg-bot") and 'SSH_PORT="2222"' in text and 'FOO="bar"' in text, text
    assert got == gwguard.read_env() == {"ADMIN_IPS_EXTRA": "10.9.1.7", "SSH_PORT": "2222", "SSH_FILTER": "1",
                                         "SSH_ALLOW": "home2.dyn.example 203.0.113.7/32", "FOO": "bar"}, got
    assert gwguard.read_extra() == ["10.9.1.7"]
    gwguard.write_extra(["10.9.1.8", "192.168.1.0/24"])
    assert gwguard.read_extra() == ["10.9.1.8", "192.168.1.0/24"]
    with pytest.raises(ValueError):
        gwguard.write_extra(["not-an-ip"])
    assert gwguard.read_extra() == ["10.9.1.8", "192.168.1.0/24"], "отказ ничего не пишет"


def test_a_failed_env_write_rolls_the_keep_block_back(gw_core, tmp_path, monkeypatch):
    """Блок настроек с сервера: запись firewall.env не удалась (диск) —
    записанное в conf откатывается, ответ — «не применено» со словами, а не
    исключение мимо отката (вопрос остался бы, а conf — наполовину новым)."""
    import shutil
    from awgbot.common import settings
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    from tests.conftest import _CONF_COPY, restore_settings
    d = tmp_path / "conf"
    shutil.copytree(_CONF_COPY, d)
    settings.init(d)
    try:
        settings.set_value("quiet_hours.quiet_hours_start", 23)
        db = Database(tmp_path / "gw.db")
        db.init_schema()
        svc = GatewayServices(db)

        def full(path, data, *, mode=0o600):
            raise OSError(28, "No space left on device")
        monkeypatch.setattr(gw_core.host, "write", full)
        res = svc.keep_apply({"conf": {"quiet_hours.quiet_hours_start": 18}, "fw": {"SSH_FILTER": "1"}})
        assert res["ok"] is False and res["error"], res
        assert settings.get("quiet_hours.quiet_hours_start") == 23, "conf не откатился"
    finally:
        restore_settings()


def test_the_forward_read_with_both_its_programs_fits_in_its_time_class():
    """`fw.gw_forward` — две программы по сроку чтения (`nft` цепочки и
    `iptables -S`): в класс «чтение» не укладываются, класс — «применение»."""
    from awgbot.common import timeouts
    from awgbot.proto.ops import time_ms
    host = FakeHost()
    host.on(FWD_LIST, _fwd("drop"))
    host.on(IPT_FWD, Done(0, IPT_OURS, ""))
    GwTables(host).forward()
    spent = sum(e.timeout for e in host.events if e.kind == "run")
    ceiling = time_ms(fw_api.Api.gw_forward)
    assert ceiling == timeouts.CLASS_MS["apply"], ceiling
    assert spent > timeouts.CLASS_MS["read"] / 1000, "программы укладываются в чтение — проверка ни о чём"
    assert spent < ceiling / 1000, f"сроки программ {spent} с — не меньше потолка операции"
