"""core: помощники локальной сети шлюза (`core/lan/`) — `awg-lan-lists.sh`,
`awg-lan-domain.sh`, `awg-lan-services.sh` заданиями; перечень помощников у
исполнителя; фасад агента `infra/gwguard/lan.py` поверх core.

Хост — подставной (`FakeHost`): помощник — его ответ, видно аргументы,
окружение и срок каждого прогона, входные файлы — в его памяти.

Цена ошибки:
- каталог программ администратора открыт исполнителю целиком — core от root
  запускает любой файл, который там окажется;
- домен с дефиса или строка канала с переводом строки доходят до помощника —
  опция вместо домена, чужая директива в конфиге резолвера;
- входной файл пишет не core или пишет до своей очереди — идущий прогон читает
  чужой текст;
- отказ, срок или «нет скрипта» приняты за успех — бот показывает «добавлен»,
  а списки прежние; сервер считает канон применённым;
- обрезанный вывод `list` читается как удаление доменов на всех шлюзах;
- две правки разом — два рестарта резолвера и перемешанные файлы;
- гостевой экземпляр дошёл до core хоста.
"""
from __future__ import annotations

import errno
import threading
import time

import pytest

from awgbot.common import config, smbdns
from awgbot.core.job import api as job_api
from awgbot.core.job.model import OUT_MAX
from awgbot.core.lan import api as lan_api
from awgbot.core.lan import ops as L
from awgbot.core.lan.model import DOMAINS, OUT_FULL, Output
from awgbot.core.lan.ops import Lan
from awgbot.core.os.host import Done, LinuxHost, program_of
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import LAN_DOMAIN, LAN_HELPERS, LAN_LISTS, LAN_SERVICES
from awgbot.domain import gwownlists, gwservices
from awgbot.infra import coreclient, gwguard
from awgbot.infra.gwguard import lan as facade
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import SCRIPTS, FakeHost, LanHelpers, core_over

pytestmark = pytest.mark.unit

SVC_TEXT = ("# awg-bot (шлюз): сервисы соседних сетей. Владелец — awg-lan-services.sh.\n# hash=abc\n"
            "local=/awg.internal/\nhost-record=naspi5.awg.internal,10.240.1.10\n")
NO_SCRIPT = "отсутствует скрипт — «🚑 Восстановить»; не поможет — обнови агента шлюза: скрипты приезжают с ним"


class _Lan:
    """Модуль над подставным хостом и своим реестром заданий; помощники на диске."""

    def __init__(self):
        self.host = FakeHost(scripts=(SCRIPTS,), helpers=LAN_HELPERS)
        self.helpers = LanHelpers(self.host, present=True)
        self.jobs = Jobs()
        self.lan = Lan(self.host, self.jobs)

    def done(self, started):
        job = self.jobs.wait(started.job, 5)
        assert job.done, job
        return job

    def runs(self):
        return [e for e in self.host.events if e.kind == "run"]


@pytest.fixture()
def m():
    return _Lan()


# ── исполнитель: перечень помощников ─────────────────────────────────────────

def test_the_executor_runs_exactly_the_named_helpers_and_not_their_folder():
    for path in LAN_HELPERS:
        assert program_of([path], (), (SCRIPTS,), LAN_HELPERS) == path.rsplit("/", 1)[1]
    for other in ("/usr/local/sbin/other.sh", "/usr/local/sbin/awg-lan-lists.sh.bak",
                  "/usr/local/sbin/../sbin/awg-lan-lists.sh", "/usr/local/sbin/"):
        with pytest.raises(ValueError):
            program_of([other], (), (SCRIPTS,), LAN_HELPERS)
    with pytest.raises(ValueError):
        program_of([LAN_LISTS], (), (SCRIPTS,))          # без перечня помощник — чужой файл
    with pytest.raises(ValueError):
        FakeHost(scripts=(SCRIPTS,)).run([LAN_LISTS], timeout=1.0)


@pytest.mark.parametrize("bad", ["usr/local/sbin/x.sh", "/usr/local/sbin/", "/usr/local/../x.sh"])
def test_the_helpers_list_takes_only_full_file_paths(bad):
    with pytest.raises(ValueError):
        LinuxHost(helpers=(bad,))


def test_the_agent_and_core_name_the_same_helpers_and_terms():
    assert (gwguard.LAN_LISTS_SCRIPT, gwguard.LAN_DOMAIN_SCRIPT, gwguard.LAN_SERVICES_SCRIPT) == LAN_HELPERS
    assert (gwguard.LAN_LISTS_TIMEOUT, gwguard.LAN_SCRIPT_TIMEOUT, gwguard.OWN_FILL_TIMEOUT) == (
        L.LISTS_S, L.EDIT_S, L.FILL_S)
    assert gwguard.LAN_FEED_DIR == L.FEED_DIR and DOMAINS >= gwownlists.MAX_DOMAINS
    assert L.EDIT_S >= 60 + 90, "срок короче ожидания замка списков и рабочего шага"
    assert gwservices.LINE_RES is smbdns.LINE_RES and gwservices.lines_ok is smbdns.lines_ok


def test_the_contract_has_exactly_these_operations():
    ops = ops_of(lan_api.Api, "lan")
    assert set(ops) == {"lists_refresh", "domain_edit", "domain_list", "domain_sync", "domain_fill",
                        "services_put", "output"}
    assert {n for n, fn in ops.items() if kind_of(fn) == "read"} == {"domain_list", "output"}
    assert time_ms(ops["domain_list"]) >= L.LIST_S * 1000


# ── списки ───────────────────────────────────────────────────────────────────

def test_lists_refresh_is_a_job_with_the_long_term_and_the_feed_dir_only_when_asked(m):
    m.host.on((LAN_LISTS,), Done(0, "1\n2\n", "3\n"))
    job = m.done(m.lan.lists_refresh(False))
    assert (job.kind, job.ok, job.how, job.out) == ("lanlists", True, "", "1\n2\n3")
    job = m.done(m.lan.lists_refresh(True))
    first, second = m.runs()
    assert (first.argv, first.env, first.timeout) == ((LAN_LISTS,), {}, 600.0)
    assert second.env == {"AWG_LAN_FROM": "/var/lib/awg-gw/feed"} and second.argv == (LAN_LISTS,)


def test_a_helper_refusal_and_a_term_are_results_not_successes(m):
    m.host.on((LAN_LISTS,), Done(75, "", "обновление уже идёт\n"))
    job = m.done(m.lan.lists_refresh(False))
    assert (job.ok, job.how, job.out) == (False, "rc 75", "обновление уже идёт")
    m.host.on((LAN_LISTS,), ApiError("failed", {"cmd": "awg-lan-lists.sh", "why": "timeout", "tail": ""}))
    job = m.done(m.lan.lists_refresh(False))
    assert (job.ok, job.how, job.out) == (False, "timeout", "скрипт awg-lan-lists.sh не отработал за 600 с")


def test_a_missing_helper_is_refused_before_any_job(m):
    m.helpers.drop()
    calls = [lambda: m.lan.lists_refresh(False), lambda: m.lan.domain_edit("add", ("a.com",), True),
             m.lan.domain_list, lambda: m.lan.domain_sync("vpn a.com\n"), lambda: m.lan.domain_fill(("a.com",)),
             lambda: m.lan.services_put(""), lambda: m.lan.services_put(SVC_TEXT)]
    for call in calls:
        with pytest.raises(ApiError) as ei:
            call()
        assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "script"}), ei.value
    assert m.host.events == [] and m.jobs.running() == ()


def test_a_second_job_of_the_same_kind_is_busy_and_other_kinds_go_alongside(m):
    go = threading.Event()
    m.host.on((LAN_DOMAIN, "add"), lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1])
    first = m.lan.domain_edit("add", ("a.com",), True)
    try:
        for again in (lambda: m.lan.domain_edit("del", ("a.com",), True), lambda: m.lan.domain_sync("")):
            with pytest.raises(ApiError) as ei:
                again()
            assert (ei.value.name, ei.value.data) == ("busy", {"why": "job", "kind": "landomain"}), ei.value
        assert OWN_NEW not in m.host.files, "входной файл записан под идущим прогоном того же вида"
        assert m.done(m.lan.domain_fill(("a.com",))).ok and m.done(m.lan.lists_refresh(False)).ok
        assert m.lan.domain_list().ok, "чтение списка ждёт правку"
    finally:
        go.set()
    assert m.done(first).ok


# ── свои списки ──────────────────────────────────────────────────────────────

OWN_NEW, FILL_NEW, SVC_NEW = "/var/lib/awg-gw/own-lists.new", "/var/lib/awg-gw/own-fill.new", \
    "/var/lib/awg-gw/peer-services.conf.new"


def test_domain_edit_passes_the_command_and_domains_and_marks_html_by_request(m):
    m.host.on((LAN_DOMAIN,), Done(0, "<code>a.com</code>: добавлен\n", ""))
    job = m.done(m.lan.domain_edit("add", ("a.com", "xn--p1ai.b.org"), True))
    assert (job.kind, job.ok, job.out) == ("landomain", True, "<code>a.com</code>: добавлен")
    m.done(m.lan.domain_edit("del", ("a.com",), False))
    first, second = m.runs()
    assert (first.argv, first.env, first.timeout) == ((LAN_DOMAIN, "add", "a.com", "xn--p1ai.b.org"), {"AWG_HTML": "1"}, 150.0)
    assert (second.argv, second.env) == ((LAN_DOMAIN, "del", "a.com"), {})


@pytest.mark.parametrize("bad", ["-rf", "--help", "a.com\nb.com", "a b.com", "a.com;id", "https://a.com", "", "д.рф",
                                 "a" * 254])
def test_a_domain_that_could_read_as_an_option_or_carry_more_never_reaches_the_helper(m, bad):
    for call in (lambda: m.lan.domain_edit("add", ("ok.com", bad), True), lambda: m.lan.domain_fill((bad,))):
        with pytest.raises(ApiError) as ei:
            call()
        assert ei.value.name == "invalid", ei.value
    with pytest.raises(ApiError):
        m.lan.domain_edit("list", ("a.com",), True)
    with pytest.raises(ApiError):
        m.lan.domain_edit("add", (), True)
    assert m.host.events == []


def test_the_wire_limits_the_number_and_length_of_domains(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,), helpers=LAN_HELPERS)
    LanHelpers(host, present=True)
    lan = remote(lan_api.Api, "lan", _link(tmp_path, host))
    for call in (lambda: lan.domain_edit("add", tuple(f"d{i}.com" for i in range(DOMAINS + 1)), True),
                 lambda: lan.domain_edit("add", ("a" * 254,), True), lambda: lan.domain_edit("sync", ("a.com",), True),
                 lambda: lan.domain_sync("vpn a.com\n" * 20000), lambda: lan.services_put("#" * ((1 << 16) + 1))):
        with pytest.raises(ValueError):
            call()
    assert host.events == []


def test_domain_list_returns_the_whole_output_and_refuses_one_over_the_limit(m):
    text = "".join(f"vpn d{i}.example.com\n" for i in range(DOMAINS))
    assert len(text) > OUT_MAX
    m.host.on((LAN_DOMAIN, "list"), Done(0, text, ""))
    assert m.lan.domain_list() == Output(True, text.strip())
    assert (m.runs()[0].argv, m.runs()[0].timeout) == ((LAN_DOMAIN, "list"), 30.0)
    m.host.on((LAN_DOMAIN, "list"), Done(0, "x" * (OUT_FULL + 1), ""))
    with pytest.raises(ApiError) as ei:
        m.lan.domain_list()
    assert ei.value.name == "limit", ei.value
    m.host.on((LAN_DOMAIN, "list"), ApiError("failed", {"cmd": "awg-lan-domain.sh", "why": "timeout", "tail": ""}))
    assert m.lan.domain_list() == Output(False, "скрипт awg-lan-domain.sh не отработал за 30 с")


def test_domain_sync_writes_the_file_itself_inside_the_job_and_names_its_path(m):
    text = gwownlists.render_sync({"b.org": "ru", "a.com": "vpn"})
    job = m.done(m.lan.domain_sync(text))
    assert job.ok and job.kind == "landomain"
    assert m.host.kinds() == ["mkdir", "write", "run"]
    mk, wr, run = m.host.events
    assert (mk.path, mk.mode) == ("/var/lib/awg-gw", 0o700)
    assert (wr.path, wr.data, wr.mode) == (OWN_NEW, text.encode(), 0o600)
    assert (run.argv, run.env, run.timeout) == ((LAN_DOMAIN, "sync", OWN_NEW), {}, 150.0)
    assert m.done(m.lan.domain_sync("")).ok, "пустой канон — пустой файл, а не отказ"
    assert m.host.files[OWN_NEW].data == b""


@pytest.mark.parametrize("bad", ["vpn a.com", "vpn a.com\n\n", "vpn -x\n", "tor a.com\n", "vpn a.com b.com\n",
                                 "vpn  a.com\n", "vpn a.com\r\n", "server=/x/1.1.1.1\n", "vpn a.com\nru\n"])
def test_a_sync_text_out_of_shape_is_refused_before_the_file(m, bad):
    with pytest.raises(ApiError) as ei:
        m.lan.domain_sync(bad)
    assert (ei.value.name, ei.value.data.get("path")) == ("invalid", "text"), ei.value
    assert m.host.events == []


def test_a_sync_text_longer_than_the_canon_is_refused(m):
    with pytest.raises(ApiError):
        m.lan.domain_sync("".join(f"vpn d{i}.com\n" for i in range(DOMAINS + 1)))
    assert m.done(m.lan.domain_sync("".join(f"vpn d{i}.com\n" for i in range(DOMAINS)))).ok


def test_domain_fill_writes_one_domain_per_line_and_has_the_long_term(m):
    job = m.done(m.lan.domain_fill(("a.com", "b.org")))
    assert job.ok and job.kind == "lanfill"
    wr, run = m.host.events[1:]
    assert (wr.path, wr.data, wr.mode) == (FILL_NEW, b"a.com\nb.org\n", 0o600)
    assert (run.argv, run.timeout) == ((LAN_DOMAIN, "fill", FILL_NEW), 1800.0)


def test_a_file_that_could_not_be_written_is_a_result_with_the_errno_and_no_run(m, monkeypatch):
    def full(path, data, *, mode=0o600):
        raise OSError(errno.ENOSPC, "No space left on device", path)
    monkeypatch.setattr(m.host, "write", full)
    for start in (lambda: m.lan.domain_sync("vpn a.com\n"), lambda: m.lan.domain_fill(("a.com",)),
                  lambda: m.lan.services_put(SVC_TEXT)):
        job = m.done(start())
        assert (job.ok, job.how) == (False, "write ENOSPC"), job
        assert "/var/lib" not in job.out
    assert m.runs() == []


# ── записи сервисов ──────────────────────────────────────────────────────────

def test_services_put_writes_the_records_itself_and_an_empty_text_takes_them_off(m):
    job = m.done(m.lan.services_put(SVC_TEXT))
    assert job.ok and job.kind == "lansvc"
    wr, run = m.host.events[1:]
    assert (wr.path, wr.data, wr.mode) == (SVC_NEW, SVC_TEXT.encode(), 0o600)
    assert (run.argv, run.env, run.timeout) == ((LAN_SERVICES, SVC_NEW), {}, 150.0)
    before = len(m.host.events)
    assert m.done(m.lan.services_put("")).ok
    assert [(e.kind, e.argv) for e in m.host.events[before:]] == [("run", (LAN_SERVICES,))]


@pytest.mark.parametrize("bad", ["server=/example.com/1.1.1.1\n", SVC_TEXT + "conf-file=/etc/passwd\n",
                                 "address=/#/10.0.0.1\n", SVC_TEXT.replace("\n", "\r\n"), "local=/awg.internal/\0\n"])
def test_a_records_line_outside_the_whitelist_is_refused_before_the_file(m, bad):
    with pytest.raises(ApiError) as ei:
        m.lan.services_put(bad)
    assert (ei.value.name, ei.value.data.get("path")) == ("invalid", "text"), ei.value
    assert m.host.events == []


# ── вывод целиком ────────────────────────────────────────────────────────────

def test_the_whole_output_of_a_finished_lan_job_is_readable_and_other_jobs_are_not(m):
    long = "".join(f"<code>d{i}.example.com</code>: добавлен\n" for i in range(DOMAINS)).strip()
    m.host.on((LAN_DOMAIN, "add"), Done(0, long, ""))
    started = m.lan.domain_edit("add", ("a.com",), True)
    job = m.done(started)
    assert len(job.out) == OUT_MAX < len(long)
    assert m.lan.output(started.job) == Output(True, long)
    from awgbot.core.link.model import Script
    other = m.jobs.start("zone", lambda: Script(True, "", "чужое"))
    m.jobs.wait(other, 5)
    go = threading.Event()
    m.host.on((LAN_LISTS,), lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1])
    running = m.lan.lists_refresh(False)
    try:
        for ident in (other, "0123456789abcdef", running.job):
            with pytest.raises(ApiError) as ei:
                m.lan.output(ident)
            assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "unknown"), ei.value
    finally:
        go.set()
    m.done(running)


# ── провод ───────────────────────────────────────────────────────────────────

def _link(tmp_path, host, client="agent"):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return ip


@pytest.mark.parametrize("client", ["agent", "open", "cli", "guest"])
def test_only_the_agent_class_sees_the_lan_operations(tmp_path, client):
    ip = _link(tmp_path, FakeHost(scripts=(SCRIPTS,), helpers=LAN_HELPERS), client)
    seen = set()
    for op in sorted(ops_of(lan_api.Api, "lan")):
        try:
            ip.call(f"lan.{op}", {})
            seen.add(op)
        except RemoteError as e:
            if e.name != "unknown_op":
                seen.add(op)
    assert seen == (set(ops_of(lan_api.Api, "lan")) if client == "agent" else set()), seen


def test_a_job_started_over_the_wire_is_waited_through_the_job_module(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,), helpers=LAN_HELPERS)
    LanHelpers(host, present=True)
    host.on((LAN_LISTS,), Done(0, "готово\n", ""))
    ip = _link(tmp_path, host)
    started = remote(lan_api.Api, "lan", ip).lists_refresh(True)
    job = remote(job_api.Api, "job", ip).wait(started.job, 5)
    assert (job.kind, job.ok, job.out) == ("lanlists", True, "готово")


# ── фасад агента: infra/gwguard/lan.py поверх core ───────────────────────────

@pytest.fixture()
def core(core_inproc, monkeypatch, tmp_path):
    """Core прежнего процесса (LocalCore): помощники на диске core и у агента."""
    core_inproc.lan.put()
    here = tmp_path / "awg-lan-domain.sh"
    here.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(gwguard, "LAN_DOMAIN_SCRIPT", str(here))
    monkeypatch.setattr(facade, "JOB_POLL_S", 0)
    return core_inproc


def test_the_facade_lists_keep_three_last_lines_and_pass_the_feed_flag(core):
    core.host.on((LAN_LISTS,), Done(0, "1\n2\n3\n", "4\n"))
    assert gwguard.run_lan_lists() == (True, "2\n3\n4")
    assert gwguard.run_lan_lists(from_dir=gwguard.LAN_FEED_DIR) == (True, "2\n3\n4")
    assert [e.env for e in core.lan.runs] == [{}, {"AWG_LAN_FROM": gwguard.LAN_FEED_DIR}]
    core.host.on((LAN_LISTS,), Done(1, "", "фид не скачался\n"))
    assert gwguard.run_lan_lists() == (False, "фид не скачался")


def test_the_facade_waits_for_the_job_by_polling(core):
    go = threading.Event()
    core.host.on((LAN_LISTS,), lambda argv, stdin: (go.wait(5), Done(0, "готово\n", ""))[1])

    def release():
        # помощник кончает работу, когда фасад опросил задание дважды: по таймеру тест падал бы
        # на загруженной машине (поток теста мог не успеть опросить ни разу)
        end = time.monotonic() + 5
        while core.calls.count("job.wait") < 2 and time.monotonic() < end:
            time.sleep(0.01)
        go.set()
    threading.Thread(target=release, daemon=True).start()
    assert gwguard.run_lan_lists() == (True, "готово")
    assert core.calls[0] == "lan.lists_refresh" and core.calls.count("job.wait") > 1, core.calls


def test_the_facade_names_a_missing_helper_as_before(core):
    core.lan.drop()
    assert gwguard.run_lan_lists() == (
        False, "скрипта списков нет — «🚑 Восстановить»; не поможет — обнови агента шлюза: скрипты приезжают с ним")
    for call in (lambda: gwguard.run_lan_domain("add", ["a.com"]), lambda: gwguard.run_lan_domain("list", []),
                 lambda: gwguard.run_lan_domain("sync", [], text="vpn a.com\n"),
                 lambda: gwguard.run_lan_domain("fill", ["a.com"]),
                 lambda: gwguard.run_lan_services(""), lambda: gwguard.run_lan_services(SVC_TEXT)):
        assert call() == (False, NO_SCRIPT)
    assert core.lan.runs == []


def test_the_facade_names_the_term_as_before(core, monkeypatch):
    hang = ApiError("failed", {"cmd": "x", "why": "timeout", "tail": ""})
    for path in LAN_HELPERS:
        core.host.on((path,), hang)
    assert gwguard.run_lan_lists() == (False, "таймаут обновления списков")
    assert gwguard.run_lan_domain("add", ["a.com"]) == (False, "скрипт не ответил за 150 с")
    assert gwguard.run_lan_domain("sync", [], text="") == (False, "скрипт не ответил за 150 с")
    assert gwguard.run_lan_domain("fill", ["a.com"]) == (False, "скрипт не ответил за 1800 с")
    assert gwguard.run_lan_services("") == (False, "скрипт не ответил за 150 с")
    assert gwguard.run_lan_domain("list", [])[0] is False


def test_the_facade_stops_polling_a_job_that_never_ends(core, monkeypatch):
    """У опроса общий предел: срок программы с запасом. Задание, которое не
    кончается, фасад ждёт не вечно — те же слова о сроке."""
    monkeypatch.setattr(facade, "JOB_SLACK_S", -gwguard.LAN_SCRIPT_TIMEOUT)
    go = threading.Event()
    core.host.on((LAN_SERVICES,), lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1])
    try:
        assert gwguard.run_lan_services("") == (False, "скрипт не ответил за 150 с")
        assert core.calls.count("job.wait") == 1, core.calls
    finally:
        go.set()


def test_the_facade_names_a_running_job_of_the_same_kind(core, monkeypatch):
    """Задание того же вида шло дольше, чем фасад его ждёт, — «занято» словами вида."""
    monkeypatch.setattr(facade, "BUSY_WAIT_LISTS_S", 0)
    monkeypatch.setattr(facade, "BUSY_WAIT_S", 0)
    go = threading.Event()
    for path in LAN_HELPERS:
        core.host.on((path,), lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1])
    lan = coreclient.lan()
    held = [lan.lists_refresh(False), lan.domain_edit("add", ("a.com",), True), lan.services_put(""),
            lan.domain_fill(("a.com",))]
    try:
        assert gwguard.run_lan_lists() == (False, "обновление списков уже идёт")
        assert gwguard.run_lan_domain("del", ["a.com"]) == (False, "свои списки сейчас правятся — повтори позже")
        assert gwguard.run_lan_domain("sync", [], text="") == (False, "свои списки сейчас правятся — повтори позже")
        assert gwguard.run_lan_services(SVC_TEXT) == (False, "записи сервисов сейчас применяются — повтори позже")
        assert gwguard.run_lan_domain("fill", ["b.org"]) == (False, "набор уже пополняется — повтори позже")
    finally:
        go.set()
    assert all(coreclient.job().wait(s.job, 5).ok for s in held) and len(core.lan.runs) == 4


def test_the_facade_waits_for_a_running_job_of_the_same_kind_as_the_helper_used_to(core, monkeypatch):
    """Прежде помощник ждал соседа на своём замке (до минуты, списки — до двух) и
    шёл следом; так же и теперь: идёт задание того же вида — фасад пробует снова
    и применяет своё, когда то кончилось, а не отвечает «занято» сразу."""
    monkeypatch.setattr(facade, "BUSY_STEP_S", 0.05)
    go = threading.Event()
    core.host.on((LAN_DOMAIN,), lambda argv, stdin: (go.wait(5), Done(0, "готово", ""))[1])
    coreclient.lan().domain_edit("add", ("a.com",), True)
    threading.Timer(0.3, go.set).start()
    try:
        assert gwguard.run_lan_domain("del", ["a.com"]) == (True, "готово")
        assert core.calls.count("lan.domain_edit") >= 3, core.calls   # своё начало, отказы «занято», удавшееся начало
    finally:
        go.set()


def test_filling_the_set_does_not_wait_for_another_fill(core):
    """Пополнение набора идёт до получаса: второе его не ждёт — сразу «занято»."""
    go = threading.Event()
    core.host.on((LAN_DOMAIN,), lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1])
    coreclient.lan().domain_fill(("a.com",))
    try:
        assert gwguard.run_lan_domain("fill", ["b.org"]) == (False, "набор уже пополняется — повтори позже")
        assert core.calls.count("lan.domain_fill") == 2, core.calls
    finally:
        go.set()


def test_the_facade_returns_the_whole_output_of_a_long_edit(core):
    long = "".join(f"<code>d{i}.example.com</code>: добавлен\n" for i in range(300)).strip()
    assert len(long) > OUT_MAX
    core.host.on((LAN_DOMAIN, "add"), Done(0, long, ""))
    assert gwguard.run_lan_domain("add", ["a.com"]) == (True, long)
    assert core.calls[-1] == "lan.output"
    core.host.on((LAN_DOMAIN, "del"), Done(1, "", "запись списков не прошла — откатываю\n"))
    assert gwguard.run_lan_domain("del", ["a.com"]) == (False, "запись списков не прошла — откатываю")
    assert core.calls[-1] == "job.wait", "короткий вывод дочитывали"


def test_the_facade_parses_what_a_person_sent_the_way_the_helper_does(core):
    """Схема, путь и `www.` — прочь, регистр — нижний; что и после этого не из
    знаков домена, core аргументом не примет — фасад называет это прежней
    строкой помощника, остальное уходит на правку."""
    core.host.on((LAN_DOMAIN, "add"), Done(0, "<code>example.com</code>: добавлен\n", ""))
    ok, out = gwguard.run_lan_domain("add", ["https://www.Example.com/path?q=1", "-rf", "ex ample", "пример.рф"])
    assert ok and out.splitlines() == ["-rf: не похоже на домен, пропущен", "ex ample: не похоже на домен, пропущен",
                                       "пример.рф: не похоже на домен, пропущен", "<code>example.com</code>: добавлен"]
    assert core.lan.runs[-1].argv == (LAN_DOMAIN, "add", "example.com") and core.lan.runs[-1].env == {"AWG_HTML": "1"}
    before = len(core.lan.runs)
    assert gwguard.run_lan_domain("ru", ["--help"]) == (True, "--help: не похоже на домен, пропущен")
    assert len(core.lan.runs) == before, "без единого домена помощник не зовётся"
    assert gwguard.run_lan_domain("drop", ["a.com"])[0] is False and len(core.lan.runs) == before


def test_the_facade_turns_an_unwritten_file_into_an_os_error_with_the_same_errno(core, monkeypatch):
    def full(path, data, *, mode=0o600):
        raise OSError(errno.EROFS, "Read-only file system", path)
    monkeypatch.setattr(core.host, "write", full)
    for call in (lambda: gwguard.run_lan_domain("sync", [], text="vpn a.com\n"),
                 lambda: gwguard.run_lan_domain("fill", ["a.com"]), lambda: gwguard.run_lan_services(SVC_TEXT)):
        with pytest.raises(OSError) as ei:
            call()
        assert gwguard.os_error_text(ei.value) == "диск только для чтения", ei.value
    assert core.lan.runs == []


def test_the_facade_names_a_core_refusal_with_the_host_service_words(core, monkeypatch):
    def refuse(*a, **k):
        raise RemoteError("unavailable", {"why": "connect"}, via="core")
    monkeypatch.setattr(coreclient, "lan", lambda: type("X", (), {"lists_refresh": refuse, "domain_list": refuse})())
    for ok, text in (gwguard.run_lan_lists(), gwguard.run_lan_domain("list", [])):
        assert ok is False and "служба хоста отказала" in text and "core" not in text, text


def test_the_guest_instance_never_reaches_core(core, monkeypatch):
    """Гостевой экземпляр помощников хоста не зовёт: отказ словами до core."""
    monkeypatch.setattr(config, "GUEST", True)
    asked = []
    monkeypatch.setattr(coreclient, "lan", lambda: asked.append("lan") or (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(coreclient, "job", lambda: asked.append("job") or (_ for _ in ()).throw(AssertionError))
    for got in (gwguard.run_lan_lists(), gwguard.run_lan_lists(from_dir=gwguard.LAN_FEED_DIR),
                gwguard.run_lan_domain("add", ["a.com"]), gwguard.run_lan_domain("list", []),
                gwguard.run_lan_domain("sync", [], text=""), gwguard.run_lan_domain("fill", ["a.com"]),
                gwguard.run_lan_services(""), gwguard.run_lan_services(SVC_TEXT)):
        assert got[0] is False and "гостевой" in got[1], got
    assert asked == [] and core.calls == [] and core.host.events == [], "гость дошёл до core"
