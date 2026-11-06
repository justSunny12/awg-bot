"""Сборка исполнителя core (core/server.py): классы клиентов, привет, акторы,
доли потоков, класс по пользователю сокета.

Цена ошибки: core — единственная часть с правами root. Класс `guest`,
назвавшийся частью `agent`, — гостевой агент с полным словарём команд;
актор, принятый core, — команда «от имени» человека, которого core не умеет
проверить; операция, открытая гостю, процессу открытия резерва или
терминалу без записи в реестре, — чтение пиров чужих интерфейсов мимо
агента. Любой uid, принятый как `agent`, — команды root от кого угодно на
хосте; доли потоков не по классам — сервер сокета не поднимается вовсе.
"""
import asyncio
import os

import pytest

from awgbot.core import server
from awgbot.core.os.host import Done
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.fds import Cred
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import UnixServer
from awgbot.proto.transport.sync import SyncClient
from tests.corekit import FakeHost, core_over
from tests.protokit import sock_dir

pytestmark = pytest.mark.unit

KEY = "q6urq6urq6urq6urq6urq6urq6urq6urq6urq6urq6s="
PEER = "\t".join([KEY, "(none)", "(none)", "10.8.1.2/32", "off"])
DUMP = "IFACE\tPUB\t51820\toff\n" + PEER + "\n"


def _host():
    host = FakeHost()
    host.on(("awg", "show"), Done(0, DUMP, ""))
    return host


def _client(host, client, part=None):
    return InProc(core_over(host).dispatcher, client=client, part=part or client, via="core")


def test_classes_and_primary():
    assert server.CLASSES == frozenset({"agent", "guest", "open", "cli"})
    assert server.PRIMARY == frozenset({"agent"}), "без записи в реестре операция открыта не только агенту"


def test_every_class_has_a_named_thread_share():
    """Доля потоков — ровно по классам: класс без доли сервер сокета не примет."""
    assert set(server.SHARES) == server.CLASSES
    assert all(type(n) is int and n > 0 for n in server.SHARES.values()), server.SHARES


async def test_unix_server_starts_with_core_shares_and_answers_iface_show():
    """Сборка годится для сокета: сервер поднимается с долями `SHARES`, агент
    (по uid процесса) делает вызов синхронным клиентом и получает пиров."""
    host = _host()
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        s = UnixServer(path, core_over(host).dispatcher, part="core",
                       classify=server.classify(agent_uid=os.getuid()), shares=server.SHARES)
        await s.start()
        c = SyncClient(path, part="agent", via="core")
        try:
            wire, fds = await asyncio.to_thread(c.call, "iface.show", {"iface": "awg0"})
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)
    assert fds == [] and [p["pub"] for p in wire] == [KEY], wire
    assert host.commands() == [("awg", "show", "awg0", "dump")]


# ── привет ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("client", sorted(server.CLASSES))
def test_each_class_may_call_itself_only_its_own_part(client):
    InProc(core_over(_host()).dispatcher, client=client, part=client, via="core").hello()
    for part in sorted(server.CLASSES - {client}):
        with pytest.raises(RemoteError) as ei:
            _client(_host(), client, part).hello()
        assert (ei.value.name, ei.value.data) == ("denied", {"why": "part"}), \
            f"класс {client} назвался частью {part}: {ei.value!r}"


@pytest.mark.parametrize("part", ["bot", "core", "root"])
def test_parts_outside_the_table_are_denied_to_the_agent(part):
    with pytest.raises(RemoteError) as ei:
        _client(_host(), "agent", part).hello()
    assert ei.value.name == "denied", ei.value


# ── акторы и классы операций ─────────────────────────────────────────────────
@pytest.mark.parametrize("actor", ["telegram:123", "cli:root", "guest:b", "system:core"])
def test_actor_in_a_core_call_is_denied(actor):
    """Акторов core не принимает: кто стоит за командой, знает агент."""
    host = _host()
    ip = _client(host, "agent")
    ip.hello()
    with pytest.raises(RemoteError) as ei:
        ip.call("iface.show", {"iface": "awg0"}, actor=actor)
    assert (ei.value.name, ei.value.data) == ("denied", {"why": "actor"}), ei.value
    assert host.events == [], "команда с актором дошла до хоста"


def test_agent_reaches_iface_show():
    host = _host()
    ip = _client(host, "agent")
    ip.hello()
    wire, _ = ip.call("iface.show", {"iface": "awg0"})
    assert [p["pub"] for p in wire] == [KEY]


@pytest.mark.parametrize("client", ["guest", "open", "cli"])
def test_iface_show_does_not_exist_for_other_classes(client):
    """Для гостя, открытия резерва и терминала `iface.show` нет — отказ тот же,
    что у несуществующей операции, и хост не тронут."""
    host = _host()
    ip = _client(host, client)
    ip.hello()
    with pytest.raises(RemoteError) as real:
        ip.call("iface.show", {"iface": "awg0"})
    with pytest.raises(RemoteError) as missing:
        ip.call("iface.nope", {"iface": "awg0"})
    assert real.value.name == missing.value.name == "unknown_op", real.value
    assert set(real.value.data) == set(missing.value.data) and real.value.data["op"] == "iface.show"
    assert host.events == [], f"класс {client} исполнил iface.show"


# ── класс по пользователю сокета ─────────────────────────────────────────────
@pytest.mark.parametrize("uid, want", [(0, "agent"), (1, None), (991, None), (65534, None)])
def test_classify_by_default_root_is_the_agent(uid, want):
    """Пока агент работает от root, root — это агент; прочим класса нет."""
    assert server.classify()(Cred(uid, 0)) == want


@pytest.mark.parametrize("uid, want", [(991, "agent"), (0, "cli"), (1000, None), (992, None), (65534, None)])
def test_classify_with_agent_user_makes_root_the_terminal(uid, want):
    """С отдельным пользователем агента root — терминал (`cli`), а не агент."""
    assert server.classify(agent_uid=991)(Cred(uid, 0)) == want, uid


# ── сборка: модули и то, что core делает сам ─────────────────────────────────
NFT_LOAD = ("nft", "-f", "-")
NFT_LIST = ("nft", "-j", "list", "set", "inet", "awg_bot_drop", "blocked4")


def test_build_carries_iface_and_fw_for_the_agent(tmp_path):
    """Оба перенесённых модуля на месте: агент читает пиров и ставит блокировки."""
    host = _host()
    ip = InProc(core_over(host, str(tmp_path)).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    wire, _ = ip.call("iface.show", {"iface": "awg0"})
    assert [p["pub"] for p in wire] == [KEY]
    got, _ = ip.call("fw.drop_put", {"addrs": ["10.8.1.7"], "gen": 1})
    assert got == {"changed": True, "gen": 1}, got
    got, _ = ip.call("fw.drop_get", {})
    assert got == {"gen": 1, "addrs": ["10.8.1.7"]}, got
    assert NFT_LOAD in host.commands(), host.commands()


def test_core_restore_and_check_reach_the_blocks(tmp_path):
    """`Core.restore` после перезапуска ставит принятый список, `Core.check`
    возвращает его, когда таблицу снесли."""
    first = _host()
    ip = InProc(core_over(first, str(tmp_path)).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    ip.call("fw.drop_put", {"addrs": ["10.8.1.7"], "gen": 1})
    host = FakeHost()
    built = core_over(host, str(tmp_path))
    built.restore()
    loads = [e.stdin for e in host.events if e.argv == NFT_LOAD]
    assert len(loads) == 1 and b"elements = { 10.8.1.7 }" in loads[0], host.commands()
    host.on(NFT_LIST, Done(1, "", "Error: No such file or directory"))   # таблицу снесли
    built.check()
    assert host.commands()[-2:] == [NFT_LIST, NFT_LOAD], host.commands()


def test_core_restore_and_check_only_read_legacy_rules_without_accepted_state(tmp_path):
    """Принятого нет и прежних правил нет: старт один раз читает цепочку
    iptables (принимать нечего), такт ничего не делает — ни набора, ни записи."""
    host = FakeHost()
    built = core_over(host, str(tmp_path))
    built.restore()
    built.check()
    assert host.commands() == [("iptables", "-w", "5", "-S", "FORWARD")], host.commands()
    assert host.kinds() == ["run"], host.kinds()


# ── модуль транзита и порядок шагов старта, такта, остановки ────────────────
ROUTE_LIST = ("nft", "-j", "list", "table", "inet", "awg_bot_route")
FW_IPT = ("iptables", "-w", "5", "-S", "FORWARD")


def test_build_carries_route_for_the_agent(tmp_path):
    """Модуль транзита в диспетчере: агент ставит набор и читает состояние."""
    from tests.corekit import RouteKernel
    host = FakeHost()
    kernel = RouteKernel(host)
    ip = InProc(core_over(host, str(tmp_path / "desired")).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    got, _ = ip.call("route.dst_ensure", {"name": "vpn_u2"})
    assert got is True, got
    got, _ = ip.call("route.state", {})
    assert got["table"] is True and [s["name"] for s in got["sets"]] == ["vpn_u2"], got
    assert kernel.sets == {"vpn_u2": []}


def _route_held(tmp_path):
    """Принятый образ транзита с прошлой жизни процесса."""
    from tests.corekit import RouteKernel
    host = FakeHost()
    RouteKernel(host)
    ip = InProc(core_over(host, str(tmp_path / "desired")).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    ip.call("route.dst_ensure", {"name": "vpn_u2"})


def test_restore_reaches_route_even_when_blocks_fail_and_raises_the_first_failure(tmp_path):
    """Отказ блокировок на старте не отменяет таблицу транзита: без неё у всех
    профилей трафик к спискам идёт мимо шлюза. Поднимается первый отказ."""
    from tests.corekit import RouteKernel
    _route_held(tmp_path)
    host = FakeHost()
    kernel = RouteKernel(host)
    host.on(FW_IPT, Done(4, "", "Another app is currently holding the xtables lock"))
    built = core_over(host, str(tmp_path / "desired"))
    with pytest.raises(Exception) as ei:
        built.restore()
    assert getattr(ei.value, "data", {}).get("cmd") == "iptables", ei.value
    assert kernel.table and "vpn_u2" in kernel.sets, "отказ блокировок отменил транзит"


def test_check_reaches_route_even_when_blocks_fail(tmp_path):
    from tests.corekit import RouteKernel
    _route_held(tmp_path)
    host = FakeHost()
    kernel = RouteKernel(host)
    host.on(FW_IPT, Done(4, "", "lock"))
    built = core_over(host, str(tmp_path / "desired"))
    with pytest.raises(Exception):
        built.check()
    assert kernel.table and "vpn_u2" in kernel.sets, "такт транзита не случился"


def test_each_runs_every_step_and_raises_the_first_failure():
    seen = []

    def step(name, error=None):
        def run():
            seen.append(name)
            if error is not None:
                raise error
        return run
    first, second = RuntimeError("первый"), ValueError("второй")
    each = server._each(step("a", first), step("b"), step("c", second), step("d"))
    with pytest.raises(RuntimeError) as ei:
        each()
    assert ei.value is first, ei.value
    assert seen == ["a", "b", "c", "d"], "отказ одного шага отменил следующие"


def test_each_without_failures_returns_quietly():
    seen = []
    server._each(lambda: seen.append(1), lambda: seen.append(2))()
    assert seen == [1, 2]


def test_core_stop_saves_the_learned_of_route(tmp_path):
    """`Core.stop` — это снимок наученного транзита: без него перезагрузка
    теряет адреса, которые резолвер из кэша уже не вернёт."""
    import json
    from tests.corekit import RouteKernel
    host = FakeHost()
    kernel = RouteKernel(host)
    built = core_over(host, str(tmp_path / "desired"))
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    ip.call("route.dst_ensure", {"name": "vpn_u2"})
    kernel.learn("vpn_u2", "198.51.100.7")
    built.stop()
    body = json.loads(host.files[str(tmp_path / "route-learned.json")].data)
    assert body["sets"] == {"vpn_u2": ["198.51.100.7"]}, body


# ── модуль перехвата DNS ─────────────────────────────────────────────────────
def test_build_carries_dns_for_the_agent(tmp_path):
    """Модуль перехвата DNS в диспетчере: агент читает, стоит ли таблица, и
    на хосте с закреплённой обвязкой ставит её генератором из каталога
    скриптов, названного сборке."""
    from tests.corekit import DNS_LIST, DNS_SCRIPT, SCRIPTS, DnsKernel
    host = FakeHost(scripts=(SCRIPTS,))
    kernel = DnsKernel(host, deployed=True)
    ip = InProc(core_over(host, str(tmp_path), scripts=SCRIPTS).dispatcher, client="agent", part="agent",
                via="core")
    ip.hello()
    got, _ = ip.call("dns.intercept_present", {})
    assert got is False, got
    ip.call("dns.intercept_apply", {})
    got, _ = ip.call("dns.intercept_present", {})
    assert got is True and kernel.present, got
    assert host.commands() == [DNS_LIST, DNS_SCRIPT, DNS_LIST], host.commands()


def test_build_without_scripts_has_dns_but_it_is_unavailable(tmp_path):
    """Сборка без каталога скриптов — модуль есть, постановка отказывает
    `unavailable{why: scripts}`, а не «нет такой операции»: бот видит причину."""
    from tests.corekit import DnsKernel
    host = FakeHost()
    DnsKernel(host, deployed=True)
    ip = InProc(core_over(host, str(tmp_path)).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    with pytest.raises(RemoteError) as ei:
        ip.call("dns.intercept_apply", {})
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"}), ei.value


def test_build_without_the_routing_unit_refuses_apply_as_not_deployed(tmp_path):
    """Сборка над хостом без юнита обвязки маршрутизации: постановка — отказ
    `not_deployed`, генератор не зовётся, а старт и такт сборки таблицу не
    ставят (перехват на адрес без резолвера оставил бы без DNS всех)."""
    from tests.corekit import SCRIPTS, DnsKernel
    host = FakeHost(scripts=(SCRIPTS,))
    kernel = DnsKernel(host)
    built = core_over(host, str(tmp_path), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    with pytest.raises(RemoteError) as ei:
        ip.call("dns.intercept_apply", {})
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "not_deployed"}), ei.value
    built.restore()
    built.check()
    assert kernel.runs == 0 and not kernel.present, host.commands()
