"""core: резолверы хоста скриптами поставки (`core/dns/setup.py`) — резолвер
администратора (`dns.admin_ensure`, действие класса «скрипт») и резолвер
пользователей (`dns.users_resolver`, задание `usersdns`) — и фасады агента
`infra/admindns.py: run / ensure`, `infra/resolver.py: run / add / remove /
ensure_dropin` поверх них.

Хост — подставной (`FakeHost`): скрипт — его ответ, видно аргументы, окружение
и срок каждого запуска; два теста гонят подставной скрипт настоящим хостом —
окружение запускающего до скрипта не доходит.

Цена ошибки:
- ненулевой код, срок или «нет скрипта» приняты за успех — бот считает резолвер
  поставленным и адрес слушаемым: двойники переезда рождаются с мёртвым DNS;
- хвост не той длины или не те слова — в журнале и в отказе переезда не та
  строка «ОШИБКА: …»;
- режим или адрес не по форме доходят до скрипта — опция вместо адреса;
- путь конфига или каталог экземпляра называет вызывающий — root пишет, куда
  скажет агент; окружение агента доходит до скрипта — чужая переменная меняет
  каталог или службу;
- два прогона скрипта резолвера пользователей разом — два рестарта и
  перемешанный конфиг; занятое задание не пережидается — старт переезда падает
  из-за подтягивания override на старте бота;
- гостевой экземпляр дошёл до службы хоста.
"""
from __future__ import annotations

import threading
import time

import pytest

from awgbot.common import config, timeouts
from awgbot.core.dns import api as dns_api
from awgbot.core.dns import setup as S
from awgbot.core.dns.setup import Setup
from awgbot.core.job import api as job_api
from awgbot.core.os import host as host_mod
from awgbot.core.os.host import Done, LinuxHost
from awgbot.core.os.jobs import Jobs
from awgbot.infra import admindns, coreclient, corejob, resolver
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import ADMIN_DNS_SCRIPT, SCRIPTS, USERS_DNS_SCRIPT, FakeHost, SetupScripts, core_over

pytestmark = pytest.mark.unit

ADMIN_ENV = {"ADMIN_ADDR": "10.255.53.53", "ADMIN_DIR": "/etc/awgbot-admin-dns"}
USERS_ENV = {"RESOLVER_CONF": "/etc/dnsmasq.d/awgbot-resolver.conf"}
TIMEOUT = ApiError("failed", {"cmd": "x", "why": "timeout", "tail": ""})


class _Setup:
    def __init__(self):
        self.host = FakeHost(scripts=(SCRIPTS,))
        self.scripts = SetupScripts(self.host)
        self.jobs = Jobs()
        self.setup = Setup(self.host, self.jobs, SCRIPTS)

    def done(self, started):
        job = self.jobs.wait(started.job, 5)
        assert job.done, job
        return job

    def runs(self):
        return [e for e in self.host.events if e.kind == "run"]


@pytest.fixture()
def m():
    return _Setup()


def _link(tmp_path, host, client="agent"):
    ip = InProc(core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS).dispatcher, client=client, part=client,
                via="core")
    ip.hello()
    return ip


# ── договор ──────────────────────────────────────────────────────────────────

def test_the_contract_classes_and_terms():
    ops = ops_of(dns_api.Api, "dns")
    assert kind_of(ops["admin_ensure"]) == "act" and kind_of(ops["users_resolver"]) == "act"
    assert time_ms(ops["admin_ensure"]) == timeouts.LOCAL_SCRIPT * 1000
    assert S.ADMIN_S == 110.0 and S.ADMIN_WAIT_S + S.ADMIN_S < timeouts.LOCAL_SCRIPT, "замок и скрипт — внутри класса"
    assert S.USERS_S == 240.0 == resolver.RUN_S, "срок скрипта резолвера пользователей — прежний"
    assert resolver.BUSY_WAIT_S >= S.USERS_S, "идущий прогон пережидается целиком"


# ── резолвер администратора ──────────────────────────────────────────────────

def test_admin_ensure_runs_install_with_the_addresses_and_the_core_folder(m):
    m.scripts.admin_answer = Done(0, "[admin-dns] конфиг без изменений\n", "")
    got = m.setup.admin_ensure("10.9.1.1", "10.255.53.53")
    assert (got.ok, got.how, got.out) == (True, "", "[admin-dns] конфиг без изменений")
    (run,) = m.runs()
    assert run.argv == (ADMIN_DNS_SCRIPT, "install", "10.9.1.1")
    assert (run.env, run.timeout) == (ADMIN_ENV, 110.0), "каталог экземпляра — константа core, срок — в классе"


def test_admin_ensure_gives_the_refusal_and_the_term_as_results(m):
    m.scripts.admin_answer = Done(1, "one\ntwo\n", "[admin-dns:ОШИБКА] нет dnsmasq\n")
    got = m.setup.admin_ensure("10.9.1.1", "10.255.53.53")
    assert (got.ok, got.how, got.out) == (False, "rc 1", "one\ntwo\n[admin-dns:ОШИБКА] нет dnsmasq")
    m.scripts.admin_answer = TIMEOUT
    got = m.setup.admin_ensure("10.9.1.1", "10.255.53.53")
    assert (got.ok, got.how, got.out) == (False, "timeout", "скрипт awg-admin-dns-setup.sh не отработал за 110 с")


def test_admin_ensure_without_the_script_is_a_host_refusal(m):
    m.scripts.admin_answer = ApiError("unavailable", {"cmd": "awg-admin-dns-setup.sh"})
    with pytest.raises(ApiError) as ei:
        m.setup.admin_ensure("10.9.1.1", "10.255.53.53")
    assert ei.value.name == "unavailable"
    with pytest.raises(ApiError) as ei:
        Setup(m.host, m.jobs, None).admin_ensure("10.9.1.1", "10.255.53.53")
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"})


def test_a_second_admin_ensure_does_not_run_alongside_the_first(m, monkeypatch):
    """Замок core перед скриптом: второй вызов ждёт секунды и получает «занято»
    — ничего не тронуто, повтор безопасен."""
    monkeypatch.setattr(S, "ADMIN_WAIT_S", 0.0)
    m = _Setup()
    entered, go = threading.Event(), threading.Event()
    m.scripts.admin_answer = lambda argv, stdin: (entered.set(), go.wait(5), Done(0, "", ""))[2]
    first = threading.Thread(target=lambda: m.setup.admin_ensure("10.9.1.1", "10.255.53.53"), daemon=True)
    first.start()
    try:
        assert entered.wait(5)
        with pytest.raises(ApiError) as ei:
            m.setup.admin_ensure("10.9.1.1", "10.255.53.53")
        assert (ei.value.name, ei.value.data["why"], ei.value.data["what"]) == ("busy", "lock", "dns.admin")
    finally:
        go.set()
        first.join(5)
    assert len(m.scripts.admin) == 1


@pytest.mark.parametrize("params", [{"upstream": "10.9.1.1; rm", "addr": "10.255.53.53"},
                                    {"upstream": "--help", "addr": "10.255.53.53"},
                                    {"upstream": "10.9.1.1", "addr": "resolver.example.org"},
                                    {"upstream": "10.9.1.256", "addr": "10.255.53.53"},
                                    {"upstream": "10.9.1.1"}, {"upstream": None, "addr": "10.255.53.53"}])
def test_admin_ensure_takes_only_addresses_over_the_wire(tmp_path, params):
    host = FakeHost(scripts=(SCRIPTS,))
    with pytest.raises(RemoteError) as ei:
        _link(tmp_path, host).call("dns.admin_ensure", params)
    assert ei.value.name == "invalid" and host.events == [], ei.value


# ── резолвер пользователей ───────────────────────────────────────────────────

@pytest.mark.parametrize("mode, addr, argv", [("dropin", None, ("dropin",)), ("install", "10.8.1.1", ("install", "10.8.1.1")),
                                              ("add", "10.9.1.1", ("add", "10.9.1.1")),
                                              ("remove", "10.8.1.1", ("remove", "10.8.1.1"))])
def test_users_resolver_is_a_job_with_the_old_term_and_the_core_config_path(m, mode, addr, argv):
    m.scripts.users_answer = Done(0, "[resolver] готово\n", "")
    job = m.done(m.setup.users_resolver(mode, addr))
    assert (job.kind, job.ok, job.how, job.out) == ("usersdns", True, "", "[resolver] готово")
    (run,) = m.runs()
    assert (run.argv, run.env, run.timeout) == ((USERS_DNS_SCRIPT, *argv), USERS_ENV, 240.0)


def test_a_resolver_refusal_and_a_term_are_results_not_successes(m):
    m.scripts.users_answer = Done(1, "1\n2\n", "[resolver:ОШИБКА] dnsmasq не поднялся\n")
    job = m.done(m.setup.users_resolver("add", "10.9.1.1"))
    assert (job.ok, job.how, job.out) == (False, "rc 1", "1\n2\n[resolver:ОШИБКА] dnsmasq не поднялся")
    m.scripts.users_answer = TIMEOUT
    job = m.done(m.setup.users_resolver("dropin", None))
    assert (job.ok, job.how, job.out) == (False, "timeout", "скрипт awg-resolver-setup.sh не отработал за 240 с")
    m.scripts.users_answer = ApiError("unavailable", {"cmd": "awg-resolver-setup.sh"})
    job = m.done(m.setup.users_resolver("dropin", None))
    assert (job.ok, job.how) == (False, "unavailable")


@pytest.mark.parametrize("mode, addr, path, why", [("status", None, "mode", "enum"), ("plan", "10.8.1.1", "mode", "enum"),
                                                   ("add", None, "addr", "required"), ("install", None, "addr", "required"),
                                                   ("remove", None, "addr", "required"),
                                                   ("dropin", "10.8.1.1", "addr", "extra")])
def test_a_mode_outside_the_list_or_a_wrong_address_never_reaches_the_script(m, mode, addr, path, why):
    with pytest.raises(ApiError) as ei:
        m.setup.users_resolver(mode, addr)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": path, "why": why})
    assert m.host.events == [] and m.jobs.running() == ()


@pytest.mark.parametrize("params", [{"mode": "status", "addr": None}, {"mode": "add", "addr": "-h"},
                                    {"mode": "add", "addr": "10.9.1.1 10.9.2.1"}, {"mode": "add", "addr": "host.example"},
                                    {"mode": "remove"}, {"mode": ["add"], "addr": "10.9.1.1"}])
def test_the_wire_takes_only_a_listed_mode_and_an_address(tmp_path, params):
    host = FakeHost(scripts=(SCRIPTS,))
    with pytest.raises(RemoteError) as ei:
        _link(tmp_path, host).call("dns.users_resolver", params)
    assert ei.value.name == "invalid" and host.events == [], ei.value


def test_a_second_resolver_job_is_busy_while_the_first_runs(m):
    go = threading.Event()
    m.scripts.users_answer = lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1]
    first = m.setup.users_resolver("dropin", None)
    try:
        with pytest.raises(ApiError) as ei:
            m.setup.users_resolver("add", "10.9.1.1")
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "job", "kind": "usersdns"})
    finally:
        go.set()
    assert m.done(first).ok and [u[0] for u in m.scripts.users] == ["dropin"]


def test_without_the_scripts_folder_no_job_starts():
    host, jobs = FakeHost(), Jobs()
    with pytest.raises(ApiError) as ei:
        Setup(host, jobs, None).users_resolver("dropin", None)
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"})
    assert host.events == [] and jobs.running() == ()


@pytest.mark.parametrize("client", ["guest", "cli", "open"])
@pytest.mark.parametrize("op", ["dns.admin_ensure", "dns.users_resolver"])
def test_the_resolver_operations_do_not_exist_for_other_classes(tmp_path, client, op):
    host = FakeHost(scripts=(SCRIPTS,))
    with pytest.raises(RemoteError) as ei:
        _link(tmp_path, host, client).call(op, {})
    assert ei.value.name == "unknown_op" and host.events == [], ei.value


def test_a_resolver_job_started_over_the_wire_is_waited_through_the_job_module(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    host.on((USERS_DNS_SCRIPT,), Done(0, "[resolver] добавлен 10.9.1.1\n", ""))
    ip = _link(tmp_path, host)
    started = remote(dns_api.Api, "dns", ip).users_resolver("add", "10.9.1.1")
    job = remote(job_api.Api, "job", ip).wait(started.job, 5)
    assert (job.kind, job.ok, job.out) == ("usersdns", True, "[resolver] добавлен 10.9.1.1")
    got = remote(dns_api.Api, "dns", ip).admin_ensure("10.9.1.1", "10.255.53.53")
    assert got.ok and host.commands()[-1] == (ADMIN_DNS_SCRIPT, "install", "10.9.1.1")


# ── настоящий хост: окружение запускающего до скриптов не доходит ────────────

def test_on_a_real_host_the_scripts_see_only_the_named_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(host_mod, "PATH_ENV", "/usr/bin:/bin")
    for leak in ("RESOLVER_CONF", "DNSMASQ_SERVICE", "UPSTREAMS", "ADMIN_IF", "ADMIN_UNIT", "AWG_BOT_CONF_DIR", "BOT_TOKEN"):
        monkeypatch.setenv(leak, "DUMMY-from-the-caller")
    folder = tmp_path / "install"
    folder.mkdir()
    for name in (S.ADMIN_SCRIPT, S.USERS_SCRIPT):
        script = folder / name
        script.write_text('#!/bin/sh\necho "args: $*"\nenv\n', encoding="utf-8")
        script.chmod(0o755)
    jobs = Jobs()
    setup = Setup(LinuxHost(scripts=(str(folder) + "/",)), jobs, str(folder) + "/")
    job = jobs.wait(setup.users_resolver("add", "10.9.1.1").job, 30)
    assert job.ok and "args: add 10.9.1.1" in job.out, job
    got = setup.admin_ensure("10.9.1.1", "10.255.9.9")
    assert got.ok and "args: install 10.9.1.1" in got.out, got
    for out, named in ((job.out, USERS_ENV), (got.out, {**ADMIN_ENV, "ADMIN_ADDR": "10.255.9.9"})):
        env = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        assert "DUMMY-from-the-caller" not in out, f"окружение запускающего дошло до скрипта: {out}"
        assert {k: env[k] for k in named} == named
        assert set(env) - set(named) <= {"PATH", "LANG", "LC_ALL", "PWD", "SHLVL", "_", "OLDPWD"}, env


# ── фасады агента ────────────────────────────────────────────────────────────

@pytest.fixture()
def core(core_inproc, monkeypatch):
    monkeypatch.setattr(corejob, "POLL_S", 0)
    return core_inproc


def test_the_resolver_facade_asks_core_and_returns_the_script_output(core):
    core.setup.users_answer = Done(0, "[resolver] override обновлён\n", "")
    assert resolver.run("dropin") == "[resolver] override обновлён"
    assert resolver.ensure_dropin() == "[resolver] override обновлён"
    resolver.run("add", "10.9.1.1")
    assert [(m_, a) for m_, a, _env in core.setup.users] == [("dropin", ""), ("dropin", ""), ("add", "10.9.1.1")]
    assert core.calls[0] == "dns.users_resolver" and "job.wait" in core.calls


def test_add_installs_where_there_is_no_resolver_and_remove_only_takes_a_listened_address(core, monkeypatch, tmp_path):
    conf = tmp_path / "resolver.conf"
    monkeypatch.setattr(resolver, "listen_addrs", lambda path=None: [
        ln.split("=", 1)[1] for ln in (conf.read_text(encoding="utf-8") if conf.exists() else "").splitlines()])
    resolver.add("10.8.1.1")
    conf.write_text("listen-address=10.8.1.1\n", encoding="utf-8")
    resolver.add("10.9.1.1")
    resolver.remove("10.7.1.1")
    resolver.remove("10.8.1.1")
    assert [(m_, a) for m_, a, _env in core.setup.users] == [("install", "10.8.1.1"), ("add", "10.9.1.1"),
                                                             ("remove", "10.8.1.1")]


def test_the_resolver_facade_keeps_four_last_lines_of_a_refusal(core):
    core.setup.users_answer = Done(1, "1\n2\n3\n", "4\n5\n")
    with pytest.raises(resolver.ResolverError) as ei:
        resolver.run("install", "10.8.1.1")
    assert str(ei.value) == "2\n3\n4\n5"
    core.setup.users_answer = Done(7, "", "")
    with pytest.raises(resolver.ResolverError, match="^код 7$"):
        resolver.run("dropin")


def test_the_resolver_facade_names_a_term_and_a_missing_script(core):
    core.setup.users_answer = TIMEOUT
    with pytest.raises(resolver.ResolverError, match="^скрипт резолвера не отработал за 240 с$"):
        resolver.run("dropin")
    core.setup.users_answer = ApiError("unavailable", {"cmd": "awg-resolver-setup.sh"})
    with pytest.raises(resolver.ResolverError, match=r"^резолвер пользователей: служба хоста отказала \(unavailable\)$"):
        resolver.run("dropin")


def test_the_resolver_facade_waits_for_the_job_by_polling(core):
    go = threading.Event()
    core.setup.users_answer = lambda argv, stdin: (go.wait(5), Done(0, "готово\n", ""))[1]

    def release():
        end = time.monotonic() + 5
        while core.calls.count("job.wait") < 2 and time.monotonic() < end:
            time.sleep(0.01)
        go.set()
    threading.Thread(target=release, daemon=True).start()
    assert resolver.run("dropin") == "готово"
    assert core.calls.count("job.wait") > 1, core.calls


def test_the_resolver_facade_stops_polling_a_job_that_never_ends(core, monkeypatch):
    monkeypatch.setattr(corejob, "SLACK_S", -resolver.RUN_S)
    go = threading.Event()
    core.setup.users_answer = lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1]
    try:
        with pytest.raises(resolver.ResolverError, match="^резолвер пользователей: служба хоста не закончила за 0 с$"):
            resolver.run("dropin")
        assert core.calls.count("job.wait") == 1, core.calls
    finally:
        go.set()


def test_the_resolver_facade_waits_out_a_running_job_and_then_does_its_own(core, monkeypatch):
    """Прежде два прогона скрипта шли рядом; теперь второй дожидается первого: старт
    переезда не падает из-за того, что бот на старте подтягивает override."""
    monkeypatch.setattr(corejob, "BUSY_STEP_S", 0.01)
    go = threading.Event()
    core.setup.users_answer = lambda argv, stdin: (go.wait(5), Done(0, "готово", ""))[1]
    held = coreclient.dns().users_resolver("dropin", None)

    def release():
        # первое задание кончается, когда фасад получил «занято» дважды, — не по таймеру
        end = time.monotonic() + 5
        while core.calls.count("dns.users_resolver") < 3 and time.monotonic() < end:
            time.sleep(0.005)
        go.set()
    threading.Thread(target=release, daemon=True).start()
    try:
        assert resolver.run("add", "10.9.1.1") == "готово"
    finally:
        go.set()
    assert coreclient.job().wait(held.job, 5).ok
    assert [(m_, a) for m_, a, _env in core.setup.users] == [("dropin", ""), ("add", "10.9.1.1")]


def test_the_resolver_facade_names_a_job_that_stays_busy(core, monkeypatch):
    monkeypatch.setattr(resolver, "BUSY_WAIT_S", 0)
    go = threading.Event()
    core.setup.users_answer = lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1]
    held = coreclient.dns().users_resolver("dropin", None)
    try:
        with pytest.raises(resolver.ResolverError, match=r"^резолвер пользователей: служба хоста занята \(job\)$"):
            resolver.run("add", "10.9.1.1")
    finally:
        go.set()
    assert coreclient.job().wait(held.job, 5).ok and len(core.setup.users) == 1


@pytest.mark.parametrize("mode, addr", [("status", ""), ("add", ""), ("add", "не адрес"), ("dropin", "10.8.1.1")])
def test_the_resolver_facade_turns_a_call_out_of_contract_into_its_error(core, mode, addr):
    with pytest.raises(resolver.ResolverError, match="^резолвер пользователей: "):
        resolver.run(mode, addr)
    assert core.setup.users == []


@pytest.mark.parametrize("refusal, words", [
    (RemoteError("unavailable", {"why": "connect"}, via="core"), "служба хоста отказала (unavailable, connect)"),
    (RemoteError("busy", {"why": "workers"}, via="core"), "служба хоста занята (workers)"),
], ids=["unreachable", "busy"])
def test_both_facades_name_a_core_refusal_with_the_host_service_words(core, monkeypatch, refusal, words):
    def refuse(*a, **k):
        raise refusal
    monkeypatch.setattr(coreclient, "dns", lambda: type("X", (), {"users_resolver": refuse, "admin_ensure": refuse})())
    with pytest.raises(resolver.ResolverError) as ei:
        resolver.run("dropin")
    assert str(ei.value) == f"резолвер пользователей: {words}"
    with pytest.raises(admindns.AdminDnsError) as ea:
        admindns.run("install", "10.9.1.1")
    assert str(ea.value) == f"резолвер администратора: {words}"
    assert "core" not in str(ei.value) + str(ea.value)


def test_the_guest_instance_never_reaches_core(core, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    asked = []
    monkeypatch.setattr(coreclient, "_stub", lambda module, api: asked.append(module) or pytest.fail("гость у core"))
    for call in (lambda: resolver.run("dropin"), resolver.ensure_dropin, lambda: resolver.run("add", "10.9.1.1")):
        with pytest.raises(resolver.ResolverError, match="гостевой"):
            call()
    for call in (lambda: admindns.run("install", "10.9.1.1"), lambda: admindns.ensure("10.9.1.1")):
        with pytest.raises(admindns.AdminDnsError, match="гостевой"):
            call()
    assert asked == [] and core.calls == [] and core.host.events == []
