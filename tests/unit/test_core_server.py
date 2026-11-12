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
import base64
import os
import sys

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

KEY = base64.b64encode(b"\xab" * 32).decode()          # заглушка по форме ключа, не ключ
PEER = "\t".join([KEY, "(none)", "(none)", "10.8.1.2/32", "off"])
DUMP = "IFACE\tPUB\t51820\toff\n" + PEER + "\n"


def _host():
    """Хост с интерфейсом `awg0`: `iface.show` спрашивает только интерфейс, чей
    конфиг у core есть."""
    from awgbot.core.iface.ops import AWG_DIR
    from tests.corekit import File
    host = FakeHost()
    host.files[f"{AWG_DIR}/awg0.conf"] = File(b"[Interface]\n", 0o600)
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
    assert host.commands()[1:3] == [NFT_LIST, NFT_LOAD], host.commands()   # дальше — уборка прежних правил


def test_core_restore_and_check_only_read_legacy_rules_without_accepted_state(tmp_path):
    """Принятого нет и прежних правил нет: старт один раз читает цепочку
    iptables (принимать нечего), такт ничего не делает — ни набора, ни записи."""
    host = FakeHost()
    built = core_over(host, str(tmp_path))
    built.restore()
    built.check()
    assert host.commands() == [("iptables", "-w", "2", "-S", "FORWARD")], host.commands()
    assert host.kinds() == ["run"], host.kinds()


# ── модуль транзита и порядок шагов старта, такта, остановки ────────────────
ROUTE_LIST = ("nft", "-j", "list", "table", "inet", "awg_bot_route")
FW_IPT = ("iptables", "-w", "2", "-S", "FORWARD")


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
    assert (getattr(ei.value, "name", ""), getattr(ei.value, "data", {}).get("why")) == ("busy", "xtables"), ei.value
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


def test_check_brings_back_the_resolver_lists_even_when_blocks_fail(tmp_path):
    """Такт core сверяет и файл списков резолвера, и отказ блокировок его не
    отменяет: правленый руками конфиг резолвера иначе жил бы до следующей
    правки списков."""
    from awgbot.core.route import lists
    from tests.corekit import File, RouteKernel
    host = FakeHost()
    RouteKernel(host)
    built = core_over(host, str(tmp_path / "desired"))
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    ip.call("route.domains_put", {"lists": [{"name": "vpn_base", "domains": ["ozon.ru"]}]})
    want = host.files[lists.CONF].data
    host.files[lists.PINNED] = File(b"[Unit]\n", 0o644)
    host.files[lists.CONF] = File(b"# manual\n", 0o644)
    host.on(FW_IPT, Done(4, "", "lock"))
    with pytest.raises(Exception):
        built.check()
    assert host.files[lists.CONF].data == want, "такт не вернул файл списков резолвера"
    assert host.commands().count(("systemctl", "restart", lists.UNIT)) == 2, "файл возвращён без рестарта резолвера"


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


# ── класс по юниту процесса: гость и процесс открытия резерва ────────────────
# Резолвер гостевой зоны и процесс открытия резерва работают от root, как и агент
# (гостевой экземпляр — от своего пользователя, но и его класс решает юнит). Различить
# их по uid нельзя — только по юниту systemd процесса на том конце сокета. Цена ошибки:
# код второй стороны пары, дотянувшийся до сокета, получает весь словарь
# агента над ХОСТОМ — пир в VPN хоста, снятие чужих блокировок, перезапуск
# интерфейса, перехват DNS.
def _unit(name):
    asked = []

    def unit(pid):
        asked.append(pid)
        return name
    unit.asked = asked
    return unit


@pytest.mark.parametrize("name", ["awg-bot-guest.service", "awg-bot-guest-dns.service"])
@pytest.mark.parametrize("agent_uid, uid", [(0, 0), (991, 991), (991, 0)], ids=["root-agent", "own-agent", "cli"])
def test_a_process_of_a_foreign_unit_gets_no_class_whatever_its_uid(name, agent_uid, uid):
    """Процесс юнита гостя или его резолвера класса не получает — ни `agent`,
    ни `cli`, хоть uid у него тот же; спрошен юнит именно его процесса."""
    unit = _unit(name)
    assert server.classify(agent_uid, unit=unit)(Cred(uid, 0, 4242)) is None, name
    assert unit.asked == [4242], unit.asked


@pytest.mark.parametrize("name", ["awg-bot-rsvopen.service", "awg-bot-rsvopen-1.service"])
@pytest.mark.parametrize("agent_uid, uid", [(0, 0), (991, 991), (991, 0)], ids=["root-agent", "own-agent", "cli"])
def test_the_opening_process_is_class_open_whatever_its_uid(name, agent_uid, uid):
    """Процесс открытия резерва (юнит `awg-bot-rsvopen…`) — класс `open`: ему
    открыто ровно то, чем поднимают зону (`zone.store_mount`, `zone.take`,
    `zone.guest_start`, `job.wait`), а не словарь агента и не терминал, хоть
    uid у него тот же (пользователь процесса открытия — этап 6)."""
    unit = _unit(name)
    assert server.classify(agent_uid, unit=unit)(Cred(uid, 0, 4242)) == "open", name
    assert unit.asked == [4242], unit.asked


@pytest.mark.parametrize("name", ["awg-bot.service", "awg-core.service", "session-3.scope", "cron.service", "", None],
                         ids=["bot", "core", "session", "cron", "no-unit", "no-proc"])
def test_any_other_unit_or_none_keeps_the_class_by_uid(name):
    """Свой юнит, сеанс терминала, процесс без юнита и хост без /proc (`None`)
    — класс по uid, как прежде: агент работает, терминал остаётся терминалом."""
    assert server.classify(unit=_unit(name))(Cred(0, 0, 4242)) == "agent"
    assert server.classify(agent_uid=991, unit=_unit(name))(Cred(0, 0, 4242)) == "cli"
    assert server.classify(unit=_unit(name))(Cred(1000, 0, 4242)) is None


@pytest.mark.parametrize("name", ["awg-bot-guest2.service", "awg-bot-guestX.service"])
def test_units_of_the_foreign_families_are_foreign_by_prefix(name):
    """Чужие — семья юнитов по началу имени (`awg-bot-guest…`): так в чужие
    попадают и резолвер гостя (`awg-bot-guest-dns`), и юниты, которые появятся
    в этой семье позже."""
    assert server.classify(unit=_unit(name))(Cred(0, 0, 4242)) is None, name


def test_without_a_pid_the_unit_is_not_asked():
    """Ядро процесса не назвало (pid 0 — не Linux) — юнит не спрашивается,
    класс по uid."""
    def unit(pid):
        raise AssertionError(f"юнит спрошен без процесса: {pid}")
    assert server.classify(unit=unit)(Cred(0, 0)) == "agent"
    assert server.classify(unit=unit)(Cred(0, 0, 0)) == "agent"


def test_cred_carries_the_pid_and_defaults_to_zero():
    assert Cred(0, 0).pid == 0 and Cred(0, 0, 77).pid == 77


class _Proc:
    """`/proc` процесса за `open` модуля: текст `cgroup` по номеру процесса,
    исключение вместо текста, наличие `/proc/self`."""

    def __init__(self, monkeypatch, files, *, proc=True):
        self.files = files
        monkeypatch.setattr(server, "open", self.open, raising=False)
        real = os.path.isdir
        monkeypatch.setattr(server.os.path, "isdir", lambda p: proc if p == "/proc/self" else real(p))

    def open(self, path, *a, **kw):
        import io
        got = self.files.get(path, FileNotFoundError(2, "No such file or directory", path))
        if isinstance(got, BaseException):
            raise got
        return io.StringIO(got)


@pytest.mark.parametrize("text, want", [
    ("0::/system.slice/awg-bot-guest.service\n", "awg-bot-guest.service"),
    ("12:pids:/system.slice/awg-bot-rsvopen.service\n1:name=systemd:/system.slice/awg-bot-rsvopen.service\n"
     "0::/system.slice/awg-bot-rsvopen.service\n", "awg-bot-rsvopen.service"),
    ("12:cpuset:/\n0::/system.slice/awg-bot.service\n", "awg-bot.service"),
    ("0::/user.slice/user-0.slice/session-3.scope\n", "session-3.scope"),
    ("0::/init.scope\n", "init.scope"),
    ("0::/\n", ""),
    ("", ""),
], ids=["v2", "v1-hybrid", "v1-root-first", "session", "init", "root-cgroup", "empty"])
def test_unit_of_reads_the_unit_from_the_cgroup_of_the_process(monkeypatch, text, want):
    _Proc(monkeypatch, {"/proc/4242/cgroup": text})
    assert server.unit_of(4242) == want


def test_a_nested_cgroup_inside_a_foreign_unit_is_still_that_unit(monkeypatch):
    """Процесс гостя (root, а `/sys/fs/cgroup` его юниту не закрыт) может завести
    себе вложенную группу внутри своего юнита и перейти в неё: путь тогда
    кончается не именем юнита, а `…/awg-bot-guest.service/x`. Юнит процесса от
    этого не меняется — второй рубеж не должен сниматься одной `mkdir`."""
    _Proc(monkeypatch, {"/proc/4242/cgroup": "0::/system.slice/awg-bot-guest.service/payload\n"})
    assert server.unit_of(4242) == "awg-bot-guest.service", server.unit_of(4242)
    assert server.classify()(Cred(0, 0, 4242)) is None, "процесс гостя во вложенной группе получил класс агента"


@pytest.mark.parametrize("inner", ["awg-bot.service", "x/awg-bot.service", "session-1.scope"])
def test_a_nested_cgroup_named_like_another_unit_is_still_the_foreign_unit(monkeypatch, inner):
    """Вложенную группу процесс гостя называет сам — и может назвать её
    `awg-bot.service`. Юнит — первое от корня звено с именем службы, а не
    последнее: иначе одна `mkdir` выдала бы гостю класс агента."""
    _Proc(monkeypatch, {"/proc/4242/cgroup": f"0::/system.slice/awg-bot-guest.service/{inner}\n"})
    assert server.unit_of(4242) == "awg-bot-guest.service", server.unit_of(4242)
    assert server.classify()(Cred(0, 0, 4242)) is None, "процесс гостя во вложенной группе получил класс агента"


@pytest.mark.parametrize("error", [PermissionError(13, "Permission denied"), OSError(5, "Input/output error")])
def test_unreadable_cgroup_means_no_unit_seen(monkeypatch, error):
    _Proc(monkeypatch, {"/proc/4242/cgroup": error})
    assert server.unit_of(4242) == ""


def test_a_gone_process_is_no_unit_and_a_host_without_proc_is_none(monkeypatch):
    _Proc(monkeypatch, {})
    assert server.unit_of(4242) == "", "процесса нет, а /proc есть — юнита не видно"
    _Proc(monkeypatch, {}, proc=False)
    assert server.unit_of(4242) is None, "хост без /proc — узнать негде"


def test_foreign_units_name_the_real_guest_and_opening_units():
    """Имена юнитов в перечне — те, что ставит поставка: юнит гостя и его
    резолвера (`reserve-zone-setup.sh`), процесс открытия резерва
    (`openproc.OPEN_UNIT`). Переименуй юнит, не поправив перечень, — второй
    рубеж молча перестал бы работать."""
    import re
    from pathlib import Path
    from awgbot.domain.services.reserve import openproc
    script = (Path(server.__file__).resolve().parents[2] / "install" / "reserve-zone-setup.sh").read_text(
        encoding="utf-8")
    units = re.findall(r'^(?:UNIT|DNS_UNIT)="/etc/systemd/system/([a-z0-9-]+)\.service"$', script, re.M)
    assert sorted(units) == ["awg-bot-guest", "awg-bot-guest-dns"], units
    for name in units:
        assert server.classify(unit=_unit(f"{name}.service"))(Cred(0, 0, 4242)) is None, name
    assert server.classify(unit=_unit(f"{openproc.OPEN_UNIT}.service"))(Cred(0, 0, 4242)) == "open"
    assert server.OPEN_UNITS == (openproc.OPEN_UNIT,)


async def test_a_foreign_unit_process_is_turned_away_at_the_socket(monkeypatch):
    """Сквозь настоящий сокет: процесс, чей юнит чужой (здесь — сам процесс
    тестов, названный юнитом гостя), не получает ответа ни на одну операцию, и
    хост не тронут; тот же процесс со своим юнитом — агент. Номер процесса на
    том конце называет ядро только в Linux; на другой машине набора он
    дописывается к тому, что ядро назвало."""
    from awgbot.proto.transport import fds, local
    if not sys.platform.startswith("linux"):
        real = fds.peer_cred
        monkeypatch.setattr(local, "peer_cred", lambda sock: (lambda c: c and Cred(c.uid, c.gid, os.getpid()))(
            real(sock)))
    from awgbot.core.iface.ops import AWG_DIR
    from tests.corekit import File
    host = _host()
    host.files[f"{AWG_DIR}/awg0.conf"] = File(b"[Interface]\n", 0o600)   # show — только интерфейсу с конфигом
    me = os.getpid()
    for name, ok in (("awg-bot-guest.service", False), ("awg-bot.service", True)):
        with sock_dir() as dd:
            path = os.path.join(dd, "core.sock")
            s = UnixServer(path, core_over(host).dispatcher, part="core",
                           classify=server.classify(agent_uid=os.getuid(),
                                                    unit=lambda pid, n=name: n if pid == me else ""),
                           shares=server.SHARES)
            await s.start()
            c = SyncClient(path, part="agent", via="core")
            try:
                if ok:
                    await asyncio.to_thread(c.call, "iface.show", {"iface": "awg0"})
                else:
                    with pytest.raises(RemoteError):
                        await asyncio.to_thread(c.call, "iface.show", {"iface": "awg0"})
            finally:
                c.close()
                await asyncio.wait_for(s.close(), 10)
    assert host.commands() == [("awg", "show", "awg0", "dump")], "процесс чужого юнита дошёл до хоста"


# ── старт до сокета и после него ────────────────────────────────────────────
def test_restore_before_the_socket_neither_sweeps_nor_runs_the_generator_and_settle_does(tmp_path):
    """`Core.restore` (до открытия сокета) ставит только принятое: ни уборки
    прежних правил iptables (на хосте с сотнями прежних блокировок это минуты),
    ни генератора перехвата DNS (до минуты) — бот ждёт сокет секунды, и шаги его
    старта отказывали бы. Обе вещи делает `Core.settle` — сразу после сокета."""
    from tests.corekit import DNS_SCRIPT, SCRIPTS, DnsKernel, Kernel
    first = FakeHost()
    Kernel(first)
    ip = InProc(core_over(first, str(tmp_path)).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    ip.call("fw.drop_put", {"addrs": ["10.8.1.7"], "gen": 1})
    host = FakeHost(scripts=(SCRIPTS,))
    blocks = Kernel(host, legacy=("10.8.1.7", "10.8.1.9"))
    dns = DnsKernel(host, deployed=True)
    built = core_over(host, str(tmp_path), scripts=SCRIPTS)
    built.restore()
    assert blocks.set == ["10.8.1.7"], "принятый список не встал до сокета"
    assert blocks.legacy() == ["10.8.1.7", "10.8.1.9"], "уборка прежних правил пошла до сокета"
    assert DNS_SCRIPT not in host.commands() and dns.runs == 0, "генератор перехвата пошёл до сокета"
    built.settle()
    assert blocks.legacy() == [], "settle не убрал прежние правила"
    assert dns.present and dns.runs == 1, "settle не поставил таблицу перехвата"


def test_a_failed_sweep_after_the_socket_still_puts_the_dns_table_and_the_next_tick_sweeps(tmp_path):
    """Уборка прежних правил после сокета не прошла (замок xtables занят) —
    таблица перехвата всё равно ставится, а прежние правила снимает следующий
    такт (не команда блокировок: та идёт классом «применение»): принятый
    список уже стоит набором, так что прежние правила до тех пор ничего не решают."""
    from tests.corekit import IPT_LIST, SCRIPTS, DnsKernel, Kernel
    first = FakeHost()
    Kernel(first)
    ip = InProc(core_over(first, str(tmp_path)).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    ip.call("fw.drop_put", {"addrs": ["10.8.1.7"], "gen": 1})
    host = FakeHost(scripts=(SCRIPTS,))
    blocks = Kernel(host, legacy=("10.8.1.7",))
    dns = DnsKernel(host, deployed=True)
    host.on(IPT_LIST, Done(4, "", "Another app is currently holding the xtables lock"))
    built = core_over(host, str(tmp_path), scripts=SCRIPTS)
    built.restore()
    built.settle()
    assert dns.present and dns.runs == 1, "отказ уборки отменил постановку перехвата"
    assert blocks.legacy() == ["10.8.1.7"]
    host.on(IPT_LIST, blocks.ipt_list)
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    ip.call("fw.drop_put", {"addrs": ["10.8.1.7", "10.8.1.8"], "gen": 2})
    assert blocks.legacy() == ["10.8.1.7"], "команда блокировок взялась за уборку"
    try:
        built.check()
    except Exception:                                   # noqa: BLE001 — прочие модули такта здесь не предмет
        pass
    assert blocks.legacy() == [], "уборка не повторилась следующим тактом"
