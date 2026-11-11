"""core/iface — рождение и уход интерфейса сервера: `define` (скрипт
установщика заданием) и `retire` (вниз и с автозагрузки).

Хост — подставной (`FakeHost`, `Awg`): скрипт — его ответ, видно окружение и
срок запуска; задание ждём по его итогу (`job.wait`), а не по часам.

Цена ошибки:
- окружение агента или лишний ключ дошли до скрипта — он работает от root и
  пишет значения в конфиг, который awg-quick исполнит; префикс подсети или
  имя не по форме — строка конфига, собранная из пришедшего;
- отказ скрипта принят за успех — в app.yaml записан интерфейс, которого нет,
  и переезд рождает двойников в никуда; срок без предела держит кнопку;
- ключ из вывода скрипта ушёл агенту — он в журнале и в чате администратора;
- `retire` по имени линка или без конфига — снят не интерфейс сервера, а
  линк шлюза или пары (со своими маршрутами и правилами);
- интерфейс опущен мимо его юнита — юнит остаётся «active» без интерфейса в
  ядре, и возврат на прежнюю версию считает интерфейс поднятым: пользователи
  без VPN; юнит остановлен, а интерфейс, поднятый мимо него, остался в ядре —
  снятый интерфейс держит порт;
- не опустился — и с автозагрузки не снят: после перезагрузки старый
  интерфейс поднимется пустым и займёт порт; «не было в ядре» принято за
  отказ — откат подготовки шумит на пустом месте;
- сроки программ не укладываются в класс — клиент получает голый `timeout`
  и не знает исхода.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.common import timeouts
from awgbot.core.iface import api as iface_api
from awgbot.core.iface import life as L
from awgbot.core.iface.ops import AWG_DIR
from awgbot.core.job import api as job_api
from awgbot.core.os import host as H
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import SCRIPTS, Awg, FakeHost, core_over, wgkey

pytestmark = pytest.mark.unit

SCRIPT = SCRIPTS + L.SCRIPT
KEY = wgkey("PRIV")                                   # ключ по форме: в выводе и отказах его быть не должно
CONF = f"[Interface]\nPrivateKey = {KEY}\nAddress = 10.8.2.1/24\nListenPort = 443\n"
OUT = ("AWG_IF=awg1\nCONF=/etc/amnezia/amneziawg/awg1.conf\nLISTEN_PORT=443\nSUBNET_PREFIX=10.8.2\n"
       "SUBNET_CIDR=10.8.2.0/24\nSERVER_ADDR=10.8.2.1\nCREATED=1\n")
HOST_TIMEOUT = ApiError("failed", {"cmd": "x", "why": "timeout", "tail": f"PrivateKey = {KEY}"})


class Env:
    """Core над подставным хостом со скриптами поставки и клиент класса `agent`."""

    def __init__(self, *, scripts=SCRIPTS):
        self.host = FakeHost(scripts=(SCRIPTS,))
        self.awg = Awg(self.host)
        # systemd — как настоящий: остановка работающего юнита исполняет его ExecStop
        # (`awg-quick down`), неработающего — ничего; ядро видно `awg show` (Awg)
        self.active: set[str] = set()
        self.host.on(("systemctl", "stop"), self._stop)
        self.core = core_over(self.host, scripts=scripts) if scripts else core_over(self.host)
        ip = InProc(self.core.dispatcher, client="agent", part="agent", via="core")
        ip.hello()
        self.iface = remote(iface_api.Api, "iface", ip)
        self.job = remote(job_api.Api, "job", ip)

    def _stop(self, argv, stdin):
        unit = argv[2]
        if unit in self.active:
            self.active.discard(unit)
            if self.awg.kernel.pop(unit.split("@", 1)[1], None) is None:
                return Done(0, "", "")              # ExecStop отказал (интерфейса нет) — юнит всё равно остановлен
        return Done(0, "", "")

    def runs(self, head=None):
        return [e for e in self.host.events if e.kind == "run" and (head is None or e.argv[0] == head)]

    def done(self, started):
        job = self.job.wait(started.job, 30)             # ждём итога, а не часов: ответ подставного хоста мгновенный
        assert job.done, "задание не закончилось"
        return job

    def refusal(self, call, *args):
        with pytest.raises(RemoteError) as ei:
            call(*args)
        assert KEY[:12] not in repr(ei.value.data) and KEY[:12] not in str(ei.value), ei.value.data
        return ei.value


@pytest.fixture
def env():
    return Env()


# ── договор и сроки ──────────────────────────────────────────────────────────

def test_both_are_actions_of_the_apply_class_and_the_script_runs_as_a_job():
    ops = ops_of(iface_api.Api, "iface")
    assert kind_of(ops["define"]) == kind_of(ops["retire"]) == "act"
    assert time_ms(ops["define"]) == time_ms(ops["retire"]) == timeouts.CLASS_MS["apply"]
    assert L.DEFINE_S == 180 and L.DEFINE_S > timeouts.LOCAL_SCRIPT, "скрипт дольше класса — потому заданием"


def test_the_retire_deadlines_fit_inside_the_operation_class():
    """Худший путь снятия: замок, взгляд в ядро, остановка юнита на пределе, снова
    ядро, `down` мимо юнита на пределе, зависшая проверка ядра после него, зависший
    `disable` — и каждую зависшую программу хост ещё добивает (зависшая остановка
    или проверка ядра обрывает путь вниз)."""
    worst = L.RETIRE_WAIT_S + 3 * L.READ_S + L.STOP_S + L.DOWN_S + L.DISABLE_S + 2 * H.TERM_GRACE_S
    assert worst < timeouts.CLASS_MS["apply"] / 1000, worst


# ── define ───────────────────────────────────────────────────────────────────

def test_define_runs_the_installer_script_with_exactly_its_environment(env, monkeypatch):
    """Скрипту — имя, префикс, порт и каталог конфигов core; из окружения
    процесса (токен бота и прочее) — ничего."""
    monkeypatch.setenv("BOT_TOKEN", "DUMMY")
    monkeypatch.setenv("AWG_QUICK_DIR", "/tmp/elsewhere")
    env.host.on((SCRIPT,), Done(0, OUT, "[awg-server] создан\n"))
    job = env.done(env.iface.define("awg1", "10.8.2", 443))
    (run,) = env.runs(SCRIPT)
    assert run.argv == (SCRIPT,) and run.stdin is None and run.timeout == 180
    assert run.env == {"AWG_IF": "awg1", "SUBNET_PREFIX": "10.8.2", "AWG_QUICK_DIR": AWG_DIR, "LISTEN_PORT": "443"}
    assert (job.ok, job.kind, job.how) == (True, "ifdefine", "created")
    assert "LISTEN_PORT=443" in job.out.splitlines() and "[awg-server] создан" in job.out


def test_define_without_a_port_lets_the_script_choose(env):
    env.host.on((SCRIPT,), Done(0, OUT.replace("443", "31337"), ""))
    job = env.done(env.iface.define("awg1", "10.8.2", None))
    assert "LISTEN_PORT" not in env.runs(SCRIPT)[0].env
    assert "LISTEN_PORT=31337" in job.out.splitlines()


def test_an_existing_config_is_reported_as_existing(env):
    env.host.on((SCRIPT,), Done(0, OUT.replace("CREATED=1", "CREATED=0"), ""))
    assert env.done(env.iface.define("awg1", "10.8.2", 443)).how == "exists"


def test_a_failed_script_is_a_failed_job_with_its_output(env):
    env.host.on((SCRIPT,), Done(1, "", "[awg-server:ОШИБКА] awg-quick@awg1 не поднялся — конфиг убран\n"))
    job = env.done(env.iface.define("awg1", "10.8.2", 443))
    assert (job.ok, job.how) == (False, "") and "не поднялся" in job.out


def test_a_script_past_its_deadline_is_a_failed_job_without_the_host_tail(env):
    env.host.on((SCRIPT,), HOST_TIMEOUT)
    job = env.done(env.iface.define("awg1", "10.8.2", 443))
    assert not job.ok and job.out == f"скрипт {L.SCRIPT} не отработал за 180 с", job


def test_keys_in_the_script_output_do_not_leave_core(env):
    env.host.on((SCRIPT,), Done(1, f"PrivateKey = {KEY}\n", f"строка не разобрана: {KEY}\n"))
    job = env.done(env.iface.define("awg1", "10.8.2", 443))
    assert KEY[:12] not in job.out and "<key>" in job.out, job.out


def test_a_second_define_while_one_runs_is_busy(env):
    entered, release = threading.Event(), threading.Event()

    def slow(argv, stdin):
        entered.set()
        assert release.wait(60), "тест не отпустил задание"
        return Done(0, OUT, "")
    env.host.on((SCRIPT,), slow)
    first = env.iface.define("awg1", "10.8.2", 443)
    try:
        assert entered.wait(60)
        e = env.refusal(env.iface.define, "awg2", "10.8.3", None)
        assert (e.name, e.data.get("why"), e.data.get("kind")) == ("busy", "job", "ifdefine")
    finally:
        release.set()
    assert env.done(first).ok and len(env.runs(SCRIPT)) == 1


@pytest.mark.parametrize("prefix", ["10.8", "10.8.2.0", "10.8.2.", "300.8.2", "10.8.02", "10.8.2 ", "10.8.x", "",
                                    "10.8.2\nX=1"])
def test_a_subnet_prefix_out_of_shape_is_refused_before_the_job(env, prefix):
    with pytest.raises((RemoteError, ValueError)) as ei:
        env.iface.define("awg1", prefix, 443)
    if isinstance(ei.value, RemoteError):
        assert (ei.value.name, ei.value.data) == ("invalid", {"path": "subnet_prefix", "why": "shape"})
    assert env.host.events == [] and env.job.running() == ()


@pytest.mark.parametrize("iface, why", [("all", "unknown"), ("interfaces", "unknown"), ("awglink", "link"),
                                        ("awglink2", "link"), ("awgpair", "link"), ("awgrsv", "link"), ("awgq3", "link")])
def test_a_name_that_is_not_a_server_interface_is_refused(env, iface, why):
    for call, args in ((env.iface.define, (iface, "10.8.2", 443)), (env.iface.retire, (iface,))):
        e = env.refusal(call, *args)
        assert (e.name, e.data) == ("invalid", {"path": "iface", "why": why}), e.data
    assert env.host.events == []


@pytest.mark.parametrize("args", [("awg1; reboot", "10.8.2", 443), ("a" * 16, "10.8.2", 443), ("awg1", "10.8.2", 0),
                                  ("awg1", "10.8.2", 70000), ("../awg1", "10.8.2", 443)])
def test_values_out_of_the_wire_shapes_do_not_reach_core(env, args):
    with pytest.raises((ValueError, RemoteError)) as ei:
        env.iface.define(*args)
    assert not isinstance(ei.value, RemoteError) or ei.value.name == "invalid"
    assert env.host.events == []


def test_define_without_the_scripts_directory_is_unavailable():
    env = Env(scripts=None)
    e = env.refusal(env.iface.define, "awg1", "10.8.2", 443)
    assert (e.name, e.data) == ("unavailable", {"why": "scripts"}) and env.host.events == []


# ── retire ───────────────────────────────────────────────────────────────────
QUICK = "awg-quick@awg1"


def test_retire_stops_the_unit_and_takes_it_off_autostart(env):
    """Вниз — остановкой юнита: systemd после этого честно говорит «не работает»."""
    env.awg.put("awg1", CONF)
    env.active.add(QUICK)
    assert env.iface.retire("awg1") is True
    look, stop, again, disable = env.runs()
    assert (look.argv, again.argv) == (("awg", "show", "awg1", "listen-port"),) * 2
    assert (stop.argv, stop.timeout) == (("systemctl", "stop", QUICK), L.STOP_S)
    assert (disable.argv, disable.timeout) == (("systemctl", "disable", QUICK), L.DISABLE_S)
    assert "awg1" not in env.awg.kernel and QUICK not in env.active
    assert env.awg.text("awg1") == CONF, "конфиг — единственный след прежних параметров: остаётся"


def test_a_unit_active_without_its_interface_is_stopped_all_the_same(env):
    """Интерфейс опустили мимо юнита (так снимали прежние выпуски): юнит «active»,
    в ядре пусто. Остановка всё равно идёт — после неё юнит не числится работающим."""
    env.awg.put("awg1", CONF, up=False)
    env.active.add(QUICK)
    assert env.iface.retire("awg1") is False
    assert [e.argv[:2] for e in env.runs()] == [("awg", "show"), ("systemctl", "stop"), ("systemctl", "disable")]
    assert QUICK not in env.active


def test_an_interface_held_outside_its_unit_is_taken_down_by_its_config(env):
    """Юнит числится остановленным, а интерфейс в ядре (поднят мимо него): остановка
    ничего не делает — интерфейс снимает `awg-quick down` по конфигу."""
    env.awg.put("awg1", CONF)
    assert env.iface.retire("awg1") is True
    runs = env.runs()
    assert [e.argv[:2] for e in runs] == [("awg", "show"), ("systemctl", "stop"), ("awg", "show"), ("awg-quick", "down"),
                                          ("systemctl", "disable")]
    assert (runs[3].argv, runs[3].timeout) == (("awg-quick", "down", env.awg.path("awg1")), L.DOWN_S)
    assert "awg1" not in env.awg.kernel


def test_an_interface_that_was_not_up_is_not_a_refusal(env):
    """Откат подготовки и повтор финала: в ядре интерфейса уже нет — снимать
    нечего, с автозагрузки он снимается всё равно."""
    env.awg.put("awg1", CONF, up=False)
    assert env.iface.retire("awg1") is False
    assert [e.argv[:2] for e in env.runs()] == [("awg", "show"), ("systemctl", "stop"), ("systemctl", "disable")]


def test_a_down_that_fails_on_a_live_interface_is_refused_after_disable(env):
    env.awg.put("awg1", CONF)
    env.host.on(("awg-quick", "down"), Done(1, "", f"awg-quick: PostDown failed\nPrivateKey = {KEY}\n"))
    e = env.refusal(env.iface.retire, "awg1")
    assert (e.name, e.data.get("cmd"), e.data.get("why"), e.data.get("code")) == ("failed", "awg-quick", "down", 1)
    assert "PostDown failed" in e.data["tail"]
    assert env.runs()[-1].argv == ("systemctl", "disable", QUICK), "не опустился — с автозагрузки всё равно снят"


def test_a_down_past_its_deadline_is_refused_without_the_host_tail(env):
    env.awg.put("awg1", CONF)
    env.host.on(("awg-quick", "down"), HOST_TIMEOUT)
    e = env.refusal(env.iface.retire, "awg1")
    assert (e.name, e.data.get("why")) == ("failed", "timeout") and "tail" not in e.data
    assert env.runs()[-1].argv[:2] == ("systemctl", "disable")


def test_a_stop_past_its_deadline_is_not_raced_by_a_down(env):
    """Остановка не уложилась в срок — у systemd она ещё идёт: `awg-quick down`
    рядом с её ExecStop не запускается; с автозагрузки — всё равно."""
    env.awg.put("awg1", CONF)
    env.active.add(QUICK)
    env.host.on(("systemctl", "stop"), HOST_TIMEOUT)
    e = env.refusal(env.iface.retire, "awg1")
    assert (e.name, e.data.get("why")) == ("failed", "timeout") and "tail" not in e.data
    assert [e.argv[:2] for e in env.runs()] == [("awg", "show"), ("systemctl", "stop"), ("systemctl", "disable")]


@pytest.mark.parametrize("answer, name, why", [
    (Done(1, "", "Failed to disable unit: Access denied\n"), "failed", "disable"),
    (ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""}), "failed", "timeout"),
    (ApiError("unavailable", {"cmd": "systemctl"}), "unavailable", None)], ids=["code", "hang", "no-systemctl"])
def test_a_disable_that_fails_is_refused_with_the_interface_already_down(env, answer, name, why):
    env.awg.put("awg1", CONF)
    env.active.add(QUICK)
    env.host.on(("systemctl", "disable"), answer)
    e = env.refusal(env.iface.retire, "awg1")
    assert (e.name, e.data.get("cmd"), e.data.get("why")) == (name, "systemctl", why), e.data
    assert "awg1" not in env.awg.kernel, "интерфейс опущен до отказа снятия с автозагрузки"


def test_the_first_failure_is_the_one_reported(env):
    env.awg.put("awg1", CONF)
    env.host.on(("awg-quick", "down"), Done(1, "", "down failed\n"))
    env.host.on(("systemctl", "disable"), Done(1, "", "disable failed\n"))
    e = env.refusal(env.iface.retire, "awg1")
    assert (e.data.get("cmd"), e.data.get("why")) == ("awg-quick", "down")


def test_retire_without_a_config_is_refused_before_any_program(env):
    e = env.refusal(env.iface.retire, "awg7")
    assert (e.name, e.data) == ("invalid", {"path": "iface", "why": "unknown"}) and env.host.events == []


def test_retire_waits_for_the_interface_lock_and_gives_up_as_busy(env, monkeypatch):
    """Пока интерфейс правят (здесь — второй `retire` посреди остановки юнита), снятие
    не идёт рядом: не дождалось замка — `busy`, ничего не тронуто."""
    env.awg.put("awg1", CONF)
    monkeypatch.setattr(L, "RETIRE_WAIT_S", 0.0)         # замок занят — отказ сразу, без ожидания по часам
    entered, release = threading.Event(), threading.Event()

    def slow(argv, stdin):
        entered.set()
        assert release.wait(60), "тест не отпустил программу"
        return Done(0, "", "")
    env.host.on(("systemctl", "stop"), slow)
    got: list = []
    worker = threading.Thread(target=lambda: got.append(env.iface.retire("awg1")), daemon=True)
    worker.start()
    try:
        assert entered.wait(60)
        before = len(env.runs())
        e = env.refusal(env.iface.retire, "awg1")
        assert (e.name, e.data.get("why"), e.data.get("what")) == ("busy", "lock", "iface")
        assert len(env.runs()) == before, "занятый замок — ни одной программы от второго вызова"
    finally:
        release.set()
    worker.join(60)
    assert got == [True]


@pytest.mark.parametrize("client", ["guest", "open", "cli"])
def test_only_the_agent_may_define_and_retire(client):
    env = Env()
    ip = InProc(env.core.dispatcher, client=client, part=client, via="core")
    ip.hello()
    stub = remote(iface_api.Api, "iface", ip)
    for call, args in ((stub.define, ("awg1", "10.8.2", 443)), (stub.retire, ("awg1",))):
        with pytest.raises(RemoteError) as ei:
            call(*args)
        assert ei.value.name == "unknown_op"
    assert env.host.events == []
