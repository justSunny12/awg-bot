"""core: развёртывание обвязки условной маршрутизации одним заданием
(`route.provision`, `core/route/provision.py`) и фасад агента `infra/routeprov.py`.

Хост — подставной (`FakeHost`): шаг — его ответ, видно аргументы, окружение и
срок каждого запуска.

Цена ошибки:
- шаг отказал, а следующие пошли — обвязка развёрнута наполовину и выглядит
  рабочей; отказ принят за успех — бот пишет интерфейс линка в настройки и
  показывает «развёрнут» на хосте без линка;
- в итоге нет названия шага и последних строк вывода — человеку нечего чинить;
- юнит резолвера не спрошен или понят неверно — пакет ставится каждый раз либо
  обвязка останавливается на хосте с одним бинарём;
- скрипты получили окружение запускающего — чужая переменная меняет порт или
  подсеть линка;
- строка конфига с ключом из вывода скрипта линка дошла до чата;
- два развёртывания разом; гостевой экземпляр дошёл до службы хоста.
"""
from __future__ import annotations

import threading
import time

import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.core.os.jobs import Jobs
from awgbot.core.route import api as route_api
from awgbot.core.route import provision as P
from awgbot.core.route.provision import Provision
from awgbot.infra import coreclient, corejob, routeprov
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of
from tests.corekit import (ROUTE_HOST_SCRIPT, ROUTE_LINK_SCRIPT, SCRIPTS, DnsKernel, FakeHost, HostFacts, SetupScripts,
                           wgkey)

pytestmark = pytest.mark.unit

UNIT_Q = ("systemctl", "list-unit-files", "dnsmasq.service")
APT = ("apt-get", "install", "-y", "--no-install-recommends", "dnsmasq")
STEPS_ALL = [UNIT_Q, APT, (ROUTE_HOST_SCRIPT, "--apply"), (ROUTE_HOST_SCRIPT, "--install-unit"),
             (ROUTE_LINK_SCRIPT, "--apply")]
TIMEOUT = ApiError("failed", {"cmd": "x", "why": "timeout", "tail": "последняя строка\n"})


class _Prov:
    """Развёртывание над подставным хостом и своим реестром заданий."""

    def __init__(self, units=("dnsmasq.service",)):
        self.host = FakeHost(scripts=(SCRIPTS,))
        self.dns = DnsKernel(self.host)
        self.facts = HostFacts(self.host, units=units)
        self.setup = SetupScripts(self.host, dns=self.dns, facts=self.facts)
        self.jobs = Jobs()
        self.prov = Provision(self.host, self.jobs, SCRIPTS)

    def run(self):
        job = self.jobs.wait(self.prov.start().job, 5)
        assert job.done, job
        return job

    def runs(self):
        return [e for e in self.host.events if e.kind == "run"]


@pytest.fixture()
def m():
    return _Prov()


# ── договор ──────────────────────────────────────────────────────────────────

def test_provision_is_an_action_without_parameters_that_answers_with_a_job():
    import inspect
    op = ops_of(route_api.Api, "route")["provision"]
    assert kind_of(op) == "act"
    assert list(inspect.signature(op).parameters) == ["self"], "параметров нет: настройки скрипты читают сами"
    assert P.TOTAL_S == 30 + 4 * 600 and routeprov.LIMIT_S == P.TOTAL_S, "вызывающий ждёт сумму сроков шагов"


# ── шаги ─────────────────────────────────────────────────────────────────────

def test_all_steps_run_in_order_with_their_terms_and_the_result_is_the_link_output(m):
    job = m.run()
    assert (job.kind, job.ok, job.how, job.out) == ("routeprov", True, "", "link: awglink up")
    assert [(e.argv, e.timeout) for e in m.runs()] == [(UNIT_Q, 30.0)] + [(a, 600.0) for a in STEPS_ALL[2:]]
    assert m.setup.steps == ["unit", "host", "pin", "link"], "юнит резолвера есть — пакет не ставится"
    assert m.dns.deployed, "обвязка закреплена"


@pytest.mark.parametrize("answer", [Done(0, "UNIT FILE STATE\n\n0 unit files listed.\n", ""),
                                    Done(1, "dnsmasq.service enabled enabled\n", ""), Done(1, "", "")],
                         ids=["only-the-binary", "refused-with-the-name", "refused"])
def test_the_package_is_installed_when_systemd_does_not_list_the_unit(answer):
    """Пакет dnsmasq-base даёт программу без юнита — обвязка на нём честно
    останавливается. Юнит есть только при коде 0 и имени в выводе."""
    m = _Prov()
    m.host.on(UNIT_Q, answer)
    assert m.run().ok
    assert [e.argv for e in m.runs()] == STEPS_ALL
    apt = m.runs()[1]
    assert apt.timeout == 600.0 and apt.env == {"DEBIAN_FRONTEND": "noninteractive"}, "пакет без терминала вопросов не задаёт"


def test_the_scripts_get_no_environment_from_the_caller(m, monkeypatch):
    """Окружение шагов — только названное core: у скриптов оно пустое (хост
    добавит свой PATH и локаль), от процесса и от агента им ничего не достаётся."""
    monkeypatch.setenv("LINK_PORT", "1")
    monkeypatch.setenv("CLIENT_SUBNET", "192.0.2.0/24")
    m.facts.units.clear()
    assert m.run().ok
    envs = {e.argv[:2]: e.env for e in m.runs()}
    assert envs.pop(APT[:2]) == {"DEBIAN_FRONTEND": "noninteractive"}
    assert all(env == {} for env in envs.values()), envs


@pytest.mark.parametrize("step, after", [("apt", ["unit", "apt"]), ("host", ["unit", "apt", "host"]),
                                         ("pin", ["unit", "apt", "host", "pin"]),
                                         ("link", ["unit", "apt", "host", "pin", "link"])])
def test_a_refusing_step_names_itself_gives_six_last_lines_and_stops_the_rest(step, after):
    m = _Prov(units=())
    m.setup.fail[step] = Done(3, "".join(f"строка {i}\n" for i in range(1, 9)), "СТОП: причина\n")
    job = m.run()
    assert (job.ok, job.how) == (False, f"{step} rc 3")
    assert job.out.splitlines() == ["строка 4", "строка 5", "строка 6", "строка 7", "строка 8", "СТОП: причина"]
    assert m.setup.steps == after, "шаги после отказавшего не идут"


@pytest.mark.parametrize("step", ["apt", "host", "pin", "link"])
def test_a_step_over_its_term_names_itself(step):
    m = _Prov(units=())
    m.setup.fail[step] = TIMEOUT
    job = m.run()
    assert (job.ok, job.how, job.out) == (False, f"{step} timeout", "последняя строка")
    assert m.setup.steps[-1] == step


def test_the_unit_question_that_fails_stops_everything(m):
    """Вопрос о юните не ответил — ни пакета, ни скриптов: прежде голое
    исключение на этом месте оставляло экран без итога."""
    m.host.on(UNIT_Q, ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""}))
    job = m.run()
    assert (job.ok, job.how) == (False, "unit timeout") and m.setup.steps == ["unit"]
    m.host.on(UNIT_Q, ApiError("unavailable", {"cmd": "systemctl"}))
    assert m.run().how == "unit unavailable"


def test_a_step_that_cannot_start_names_the_host_refusal_without_paths(m):
    m.setup.fail["host"] = ApiError("unavailable", {"cmd": "routing-host-setup.sh"})
    assert (m.run().how, m.setup.steps) == ("host unavailable", ["unit", "host"])
    m.setup.fail["host"] = ApiError("failed", {"cmd": "routing-host-setup.sh", "why": "spawn", "os": "EACCES"})
    job = m.run()
    assert (job.ok, job.how, job.out) == (False, "host failed EACCES", "")


def test_keys_in_the_link_script_output_never_leave_core(m):
    """Скрипт линка печатает строку конфига, которую программа не приняла, — в
    ней ключ. Итог уходит агенту, в его журнал и в чат."""
    key = wgkey("link")
    m.setup.fail["link"] = Done(1, f"Line unrecognized: `PrivateKey = {key}'\n", "Configuration parsing error\n")
    job = m.run()
    assert job.how == "link rc 1" and key not in job.out and "<key>" in job.out
    del m.setup.fail["link"]
    m.setup.out["link"] = f"PublicKey = {key}\nlink: awglink up\n"
    job = m.run()
    assert job.ok and key not in job.out and job.out.endswith("link: awglink up")


def test_a_second_provision_is_busy_while_the_first_runs(m):
    go = threading.Event()
    m.setup.fail["host"] = lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1]
    first = m.prov.start()
    try:
        with pytest.raises(ApiError) as ei:
            m.prov.start()
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "job", "kind": "routeprov"})
    finally:
        go.set()
    assert m.jobs.wait(first.job, 5).ok and m.setup.steps.count("host") == 1


def test_without_the_scripts_folder_nothing_starts():
    host = FakeHost()
    jobs = Jobs()
    with pytest.raises(ApiError) as ei:
        Provision(host, jobs, None).start()
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"})
    assert host.events == [] and jobs.running() == ()


# ── фасад агента: infra/routeprov.py поверх core ─────────────────────────────

@pytest.fixture()
def core(core_inproc, monkeypatch):
    monkeypatch.setattr(corejob, "POLL_S", 0)
    return core_inproc


def test_the_facade_returns_the_tail_of_the_last_step(core):
    core.setup.out["link"] = "шаг линка\n" * 300 + "link: awglink up\n"
    tail = routeprov.provision()
    assert len(tail) == 1500 and tail.endswith("link: awglink up")
    assert core.calls[0] == "route.provision" and "job.wait" in core.calls
    assert core.setup.steps == ["unit", "host", "pin", "link"]


def test_the_facade_waits_for_the_job_by_polling(core):
    go = threading.Event()
    core.setup.fail["host"] = lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1]

    def release():
        # шаг кончается, когда фасад опросил задание дважды: по таймеру тест зависел бы от загрузки машины
        end = time.monotonic() + 5
        while core.calls.count("job.wait") < 2 and time.monotonic() < end:
            time.sleep(0.01)
        go.set()
    threading.Thread(target=release, daemon=True).start()
    assert routeprov.provision() == "link: awglink up"
    assert core.calls.count("job.wait") > 1, core.calls


@pytest.mark.parametrize("step, name", [("apt", "установка dnsmasq"), ("host", "обвязка хоста"),
                                        ("pin", "закрепление обвязки от ребута"), ("link", "линк до шлюза")])
def test_the_facade_names_a_refusing_step_as_before(core, step, name):
    core.facts.units.clear()
    core.setup.fail[step] = Done(1, "".join(f"{i}\n" for i in range(1, 9)), "")
    with pytest.raises(routeprov.ProvisionError) as ei:
        routeprov.provision()
    assert str(ei.value) == f"{name} не отработал:\n3\n4\n5\n6\n7\n8"
    core.setup.fail[step] = Done(7, "", "")
    with pytest.raises(routeprov.ProvisionError, match=f"^{name} не отработал: код 7$"):
        routeprov.provision()


def test_the_facade_names_a_term_a_missing_program_and_the_unit_question(core):
    core.setup.fail["link"] = TIMEOUT
    with pytest.raises(routeprov.ProvisionError, match="^линк до шлюза: не уложилось в срок:\nпоследняя строка$"):
        routeprov.provision()
    del core.setup.fail["link"]
    core.setup.fail["host"] = ApiError("unavailable", {"cmd": "routing-host-setup.sh"})
    with pytest.raises(routeprov.ProvisionError, match=r"^обвязка хоста: не запустилось \(программы или скрипта нет на сервере\)$"):
        routeprov.provision()
    core.host.on(UNIT_Q, ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""}))
    with pytest.raises(routeprov.ProvisionError, match="^проверка юнита dnsmasq: не уложилось в срок$"):
        routeprov.provision()
    core.host.on(UNIT_Q, ApiError("failed", {"cmd": "systemctl", "why": "spawn", "os": "EMFILE"}))
    with pytest.raises(routeprov.ProvisionError, match="^проверка юнита dnsmasq не прошла: failed EMFILE$"):
        routeprov.provision()


def test_the_facade_names_a_running_provision_and_does_not_wait_for_it(core):
    go = threading.Event()
    core.setup.fail["host"] = lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1]
    held = coreclient.route().provision()
    try:
        with pytest.raises(routeprov.ProvisionError, match="^развёртывание уже идёт — дождись его итога$"):
            routeprov.provision()
        assert core.calls.count("route.provision") == 2, "второе развёртывание не пережидает первое"
    finally:
        go.set()
    assert coreclient.job().wait(held.job, 5).ok


def test_the_facade_stops_polling_a_job_that_never_ends(core, monkeypatch):
    """У опроса общий предел — сумма сроков шагов с запасом: задание, которое не
    кончается, фасад ждёт не вечно и исход называет неизвестным."""
    monkeypatch.setattr(corejob, "SLACK_S", -routeprov.LIMIT_S)
    go = threading.Event()
    core.setup.fail["host"] = lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1]
    try:
        with pytest.raises(routeprov.ProvisionError, match="служба хоста не закончила за 0 с"):
            routeprov.provision()
        assert core.calls.count("job.wait") == 1, core.calls
    finally:
        go.set()


@pytest.mark.parametrize("refusal, words", [
    (RemoteError("unavailable", {"why": "connect"}, via="core"), "служба хоста отказала (unavailable, connect)"),
    (RemoteError("busy", {"why": "workers"}, via="core"), "служба хоста занята (workers)"),
    (RemoteError("unavailable", {"why": "scripts"}, via="core"), "служба хоста отказала (unavailable, scripts)"),
], ids=["unreachable", "busy", "no-scripts"])
def test_the_facade_names_a_core_refusal_with_the_host_service_words(core, monkeypatch, refusal, words):
    def refuse(*a, **k):
        raise refusal
    monkeypatch.setattr(coreclient, "route", lambda: type("X", (), {"provision": refuse})())
    with pytest.raises(routeprov.ProvisionError) as ei:
        routeprov.provision()
    assert str(ei.value) == f"развёртывание обвязки: {words}" and "core" not in str(ei.value)


def test_a_job_that_broke_inside_is_named_without_a_step(core):
    core.setup.fail["host"] = lambda argv, stdin: 1 / 0
    with pytest.raises(routeprov.ProvisionError, match=r"^развёртывание обвязки: служба хоста отказала \(error, "):
        routeprov.provision()


def test_the_guest_instance_never_reaches_core(core, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    asked = []
    monkeypatch.setattr(coreclient, "_stub", lambda module, api: asked.append(module) or pytest.fail("гость у core"))
    with pytest.raises(routeprov.ProvisionError, match="гостевой"):
        routeprov.provision()
    with pytest.raises(RemoteError) as ei:
        corejob.run(lambda: pytest.fail("гость начал задание"), limit=1)
    assert (ei.value.name, ei.value.data) == ("denied", {"why": "guest"})
    assert asked == [] and core.calls == [] and core.host.events == []
