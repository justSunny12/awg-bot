"""core: гостевая зона резерва (`core/zone/`) — скрипт `reserve-zone-setup.sh`
режимами, клон интерфейса основы параметрами, задания `take` и `install_tools`,
юнит гостя; права класса `open` (процесс открытия резерва); фасад агента
`infra/rsvzone.py` поверх core.

Хост — подставной (`FakeHost`): скрипт зоны — его ответ по режиму, видно
окружение, ввод и срок каждого прогона, файлы хранилища гостя — в его
памяти.

Цена ошибки:
- конфиг клона (закрытый ключ основы) в аргументах или окружении скрипта —
  виден всем в `ps` на чужом сервере; параметр протокола с переводом строки —
  лишняя директива `PostUp` в конфиге, который awg-quick исполнит от root;
- конфиг второго интерфейса лёг после прогона или читаем не только root —
  клон окна переезда не поднимется или ключ основы утечёт;
- окружение режима не то — скрипт берёт подсети и пути по умолчанию, а
  агент — свои: зона и файервол хоста расходятся; унаследованная переменная
  поднимает лишний клон;
- два `take` разом — зона собрана двумя скриптами наполовину;
- отказ скрипта принят за успех — бот считает клон поднятым, а пользователи
  без VPN; зависший скрипт без срока держит переезд;
- apt без `noninteractive` ждёт терминала; чужое имя ставит постороннее;
- процессу открытия открыто больше, чем нужно для подъёма зоны, —
  код второй стороны правит хост; гостевой экземпляр дошёл до core.
"""
from __future__ import annotations

import logging
import threading

import pytest
from pathlib import Path

from awgbot.common import config, timeouts
from awgbot.core.iface.model import Opt
from awgbot.core.job import api as job_api
from awgbot.core.os import jobs as J
from awgbot.core.os.host import Done
from awgbot.core.os.jobs import Jobs
from awgbot.core.zone import api as zone_api
from awgbot.core.zone import ops as Z
from awgbot.core.zone.model import Clone, ClonePeer, KvLine, Script, ZoneNets
from awgbot.core.zone.ops import Zone, parse_kv, render_clone
from awgbot.infra import coreclient, rsvzone
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from awgbot.util.rsvpkg import vpn as pkgvpn
from tests.corekit import SCRIPTS, FakeHost, File, core_over

pytestmark = pytest.mark.unit

# настоящая функция — до автоподмены conftest (она не даёт тестам звать apt-get)
_install_tools = rsvzone.install_tools

SCRIPT = SCRIPTS + "reserve-zone-setup.sh"
NETS = ZoneNets("169.254.77.0/30", "169.254.77.4/30", "169.254.77.8/30", "169.254.96.0/19", 100)
KEY1 = "A" * 43 + "="                           # закрытый ключ клона (DUMMY по форме)
KEY2 = "B" * 43 + "="
PUB = "C" * 43 + "="
PSK = "D" * 43 + "="
LINKS = "/var/lib/awg-test/links"
BASE_ENV = {"RSV_ZONE": Z.ZONE, "RSV_RUN": Z.RUN_DIR, "RSV_VAR": Z.VAR_DIR, "RSV_STATE_DIR": Z.STATE_DIR,
            "RSV_LINKS_DIR": LINKS, "ZONE_CIDR": "169.254.77.0/30", "ZONE_RF_CIDR": "169.254.77.4/30",
            "ZONE_TG_CIDR": "169.254.77.8/30", "ZONE_POOL": "169.254.96.0/19", "RF_TABLE": "100"}


def _clone(name="awg0", addr="10.8.1.1/24", port=51820, priv=KEY1, mtu=1376,
           opts=(Opt("Jc", "4"), Opt("H1", "100-200")), peers=(ClonePeer(PUB, PSK, "10.8.1.2"),)) -> Clone:
    return Clone(name, addr, port, priv, mtu, tuple(opts), tuple(peers))   # type: ignore[arg-type]


class _Zone:
    """Модуль зоны над подставным хостом и своим реестром заданий."""

    def __init__(self, *, scripts=SCRIPTS, programs=None):
        kw = {"scripts": (SCRIPTS,)} if programs is None else {"scripts": (SCRIPTS,), "programs": programs}
        self.host = FakeHost(**kw)
        self.jobs = Jobs()
        self.zone = Zone(self.host, self.jobs, scripts=scripts, links_dir=LINKS, state=Path("/var/lib/awg-core"))

    def runs(self):
        return [e for e in self.host.events if e.kind == "run"]

    def script_runs(self):
        return [e for e in self.runs() if e.argv[0] == SCRIPT]

    def result(self, started, seconds=5):
        return self.jobs.wait(started.job, seconds)


@pytest.fixture()
def z():
    return _Zone()


def _take(z: _Zone, clone=None, **kw):
    args = dict(extras=(), dns=("10.8.1.1",), upstreams=("198.51.100.53",), admin=("10.8.1.2",), channel_port=8789,
                probe_addr=None, probe_port=None, memory_mb=0, store_mb=0)
    args.update(kw)
    return z.zone.take(NETS, clone or _clone(), **args)


# ── конфиг клона ─────────────────────────────────────────────────────────────

def test_the_clone_config_is_the_same_text_the_package_part_gives():
    """core собирает конфиг клона из параметров тем же текстом, что раньше
    процесс открытия из части VPN: без хуков и Table, пиры и зонды ответчика —
    каждый одним /32."""
    iface = {"name": "awg0", "addr": "10.8.1.1/24", "port": 51820, "priv": KEY1, "mtu": 1376,
             "obf": {"Jc": "4", "Jmin": "10", "H1": "100-200", "H4": "1500000100-1999999999"},
             "peers": [{"pub": PUB, "psk": PSK, "ip": "10.8.1.2"}, {"pub": "E" * 43 + "=", "psk": "", "ip": "10.8.1.3"}],
             "probe_resp": "169.254.88.2/26", "probes": [{"pub": "F" * 43 + "=", "psk": "", "ip": "169.254.88.5"}]}
    text = render_clone(rsvzone.clone_of(iface))
    assert text == pkgvpn.clone_conf(iface), text
    assert "PostUp" not in text and "Table" not in text and text.count("[Peer]") == 3, text


def test_the_clone_config_without_mtu_and_psk_has_no_such_lines():
    text = render_clone(_clone(mtu=None, opts=(), peers=(ClonePeer(PUB, None, "10.8.1.2"),)))
    assert text == (f"[Interface]\nAddress = 10.8.1.1/24\nListenPort = 51820\nPrivateKey = {KEY1}\n\n"
                    f"[Peer]\nPublicKey = {PUB}\nAllowedIPs = 10.8.1.2/32\n"), text


@pytest.mark.parametrize("opt", [Opt("Jc", "4\nPostUp = id"), Opt("Jc", "4 5"), Opt("H1", "1-"), Opt("PostUp", "1"),
                                 Opt("DNS", "1"), Opt("Jc", "")], ids=["newline", "space", "half-range", "postup",
                                                                       "dns", "empty"])
def test_a_protocol_option_out_of_shape_is_refused_before_anything(z, opt):
    """Параметр протокола — только известный ключ с числом или диапазоном:
    иначе строка конфига, который awg-quick исполнит от root, собрана из
    пришедшего. Отказ — до задания и до файлов."""
    with pytest.raises(ApiError) as ei:
        _take(z, _clone(opts=(opt,)))
    assert ei.value.name == "invalid" and ei.value.data.get("why") == "shape", ei.value
    assert str(ei.value.data.get("path")).startswith("clone.opts."), ei.value
    assert z.host.events == [] and z.jobs.running() == () and z.jobs._jobs == {}


# ── окружение режимов ────────────────────────────────────────────────────────

@pytest.mark.parametrize("call, mode, extra, limit", [
    (lambda zn: zn.shell(NETS, 8787), "--shell", {"GUEST_CHANNEL_PORT": "8787"}, Z.SCRIPT_S),
    (lambda zn: zn.store_mount(NETS, 106), "--store", {"GUEST_STORE_MB": "106"}, Z.STORE_S),
    (lambda zn: zn.store_mount(NETS, 0), "--store", {}, Z.STORE_S),
    (lambda zn: zn.serve(NETS, 8443), "--serve", {"WEBHOOK_PORT": "8443"}, Z.SCRIPT_S),
    (lambda zn: zn.serve(NETS, None), "--serve", {"WEBHOOK_PORT": ""}, Z.SCRIPT_S),
    (lambda zn: zn.relay(NETS, "203.0.113.5:45877"), "--relay", {"RELAY_TO": "203.0.113.5:45877"}, Z.SCRIPT_S),
    (lambda zn: zn.relay_flush(NETS), "--relay-flush", {}, Z.STORE_S),
    (lambda zn: zn.teardown(NETS), "--teardown", {}, Z.SCRIPT_S),
    (lambda zn: zn.wipe(NETS), "--wipe", {}, Z.SCRIPT_S),
    (lambda zn: zn.guest_mem(NETS, 696), "--guest-mem", {"GUEST_MEMORY_MB": "696"}, Z.STORE_S),
    (lambda zn: zn.plan(NETS), "--plan", {}, Z.READ_S),
    (lambda zn: zn.status(NETS), "--status", {}, Z.READ_S),
], ids=["shell", "store", "store-0", "serve", "serve-none", "relay", "relay-flush", "teardown", "wipe", "guest-mem",
        "plan", "status"])
def test_each_mode_gets_exactly_its_environment_and_its_time(z, call, mode, extra, limit):
    """Окружение режима — ровно пути зоны, подсети и таблица вызова и свои
    ключи режима; ничего унаследованного. Скрипт — из каталога поставки core,
    режим — единственный аргумент."""
    call(z.zone)
    (run,) = z.script_runs()
    assert run.argv == (SCRIPT, mode), run.argv
    assert dict(run.env) == {**BASE_ENV, **extra}, dict(run.env)
    assert run.timeout == limit and run.stdin is None


def test_the_mode_times_fit_their_classes():
    """Срок прогона короче класса операции: ответ с итогом успевает уйти."""
    assert Z.SCRIPT_S < timeouts.LOCAL_SCRIPT and Z.STORE_S < timeouts.LOCAL_APPLY and Z.READ_S < timeouts.LOCAL_APPLY
    ops = ops_of(zone_api.Api, "zone")
    assert time_ms(ops["take"]) == timeouts.CLASS_MS["script"] and Z.TAKE_S > timeouts.LOCAL_SCRIPT, \
        "take — заданием: его срок дольше класса, ответ — номер сразу"
    assert {n for n, f in ops.items() if kind_of(f) == "read"} == {"plan", "status", "guest_active", "quo_status",
                                                                  "iface_show", "open_state"}


@pytest.mark.parametrize("to", ["203.0.113.5", "203.0.113.5:0", "vps.example.org:443", "203.0.113.5:443; reboot",
                                "203.0.113.5:443\nX=1", "[2001:db8::1]:443"])
def test_a_relay_target_out_of_shape_is_refused_without_a_run(z, to):
    with pytest.raises(ApiError) as ei:
        z.zone.relay(NETS, to)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "to", "why": "shape"}), ei.value
    assert z.host.events == []


@pytest.mark.parametrize("links", ["/links", "links/rel", "/var/lib/../links"])
def test_a_links_directory_out_of_shape_stops_the_build(links):
    with pytest.raises(ValueError):
        Zone(FakeHost(scripts=(SCRIPTS,)), Jobs(), scripts=SCRIPTS, links_dir=links, state=Path("/var/lib/awg-core"))


def test_the_links_directory_defaults_to_the_environment_then_the_constant(monkeypatch):
    monkeypatch.setenv("RSV_LINKS_DIR", "/srv/test/links")
    zn = _Zone()
    zn.zone = Zone(zn.host, zn.jobs, scripts=SCRIPTS, state=Path("/var/lib/awg-core"))
    zn.zone.wipe(NETS)
    assert zn.script_runs()[-1].env["RSV_LINKS_DIR"] == "/srv/test/links"
    monkeypatch.delenv("RSV_LINKS_DIR")
    zn.zone = Zone(zn.host, zn.jobs, scripts=SCRIPTS, state=Path("/var/lib/awg-core"))
    zn.zone.wipe(NETS)
    assert zn.script_runs()[-1].env["RSV_LINKS_DIR"] == Z.LINKS_DIR_DEFAULT


def test_without_the_scripts_directory_every_mode_is_unavailable():
    zn = _Zone(scripts=None)
    for call in (lambda: zn.zone.shell(NETS, 8787), lambda: zn.zone.plan(NETS), lambda: _take(zn)):
        with pytest.raises(ApiError) as ei:
            call()
        assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"}), ei.value
    assert zn.host.events == []


# ── итог режима ──────────────────────────────────────────────────────────────

def test_a_successful_mode_is_ok_with_its_last_line(z):
    z.host.on((SCRIPT,), Done(0, "шаг 1\nshell: ok\n\n", ""))
    assert z.zone.shell(NETS, 8787) == Script(True, "shell: ok", "шаг 1\nshell: ok")


def test_a_nonzero_code_is_not_ok_with_the_output_tail(z):
    """Отказ скрипта — не отказ операции: итог `ok=False` с выводом, решает агент."""
    z.host.on((SCRIPT,), Done(1, "a\nb\n", "ОШИБКА: клон не создался\n"))
    got = z.zone.teardown(NETS)
    assert got.ok is False and got.how == "" and got.out.endswith("ОШИБКА: клон не создался"), got


def test_a_hanging_script_is_a_result_naming_the_mode_and_the_time(z):
    z.host.on((SCRIPT,), ApiError("failed", {"cmd": "reserve-zone-setup.sh", "why": "timeout", "tail": ""}))
    got = z.zone.serve(NETS, 443)
    assert got == Script(False, "", f"скрипт зоны --serve не отработал за {int(Z.SCRIPT_S)} с"), got


def test_a_script_that_cannot_start_is_refused_as_is(z):
    z.host.on((SCRIPT,), ApiError("unavailable", {"cmd": "reserve-zone-setup.sh"}))
    with pytest.raises(ApiError, match="unavailable"):
        z.zone.wipe(NETS)


def test_warnings_of_a_successful_mode_go_to_the_core_journal(z, caplog):
    """«ВНИМАНИЕ» при коде 0 (NETMAP не встал, клон окна не поднялся, нет
    conntrack) — предупреждением в журнал core: вывод успешного режима никто
    не пересказывает. При отказе — нет: причина уйдёт итогом."""
    caplog.set_level(logging.DEBUG, logger="awgbot.core")
    z.host.on((SCRIPT,), Done(0, "ВНИМАНИЕ: nft не принял NETMAP\nshell: ok\n", "ВНИМАНИЕ: нет conntrack\n"))
    z.zone.shell(NETS, 8787)
    warns = [r.getMessage() for r in caplog.records if r.name == "awgbot.core" and r.levelno == logging.WARNING]
    assert warns == ["зона --shell: ВНИМАНИЕ: nft не принял NETMAP", "зона --shell: ВНИМАНИЕ: нет conntrack"], warns
    caplog.clear()
    z.host.on((SCRIPT,), Done(1, "ВНИМАНИЕ: что-то\n", "ОШИБКА: x\n"))
    z.zone.shell(NETS, 8787)
    assert not [r for r in caplog.records if r.levelno == logging.WARNING], "предупреждение при отказе"


# ── чтения ключ=значение ─────────────────────────────────────────────────────

def test_plan_and_status_are_key_value_lines(z):
    z.host.on((SCRIPT, "--plan"), Done(0, "# шапка=нет\nstore=tmpfs-noswap\n  cake = yes \nВНИМАНИЕ: x=1\n=пусто\n", ""))
    assert z.zone.plan(NETS) == (KvLine("store", "tmpfs-noswap"), KvLine("cake", "yes")), z.zone.plan(NETS)


def test_a_failed_read_is_refused_with_the_tail(z):
    z.host.on((SCRIPT, "--status"), Done(2, "", "ОШИБКА: нет netns\n"))
    with pytest.raises(ApiError) as ei:
        z.zone.status(NETS)
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "script"), ei.value
    assert "нет netns" in ei.value.data.get("tail", ""), ei.value


def test_key_value_lines_are_bounded_by_the_contract():
    """Ответ уходит по проводу: ключ по форме не длиннее 32, значение — до 256,
    строк — до 64; иначе core отказал бы собственным ответом."""
    text = "\n".join([f"k{i}={i}" for i in range(80)] + ["v=" + "x" * 300, "k" * 33 + "=1"])
    got = parse_kv(text)
    assert len(got) == 64 and got[0] == KvLine("k0", "0") and got[-1] == KvLine("k63", "63"), len(got)
    assert parse_kv("v=" + "x" * 300) == (KvLine("v", "x" * 256),)
    assert parse_kv("k" * 33 + "=1\nключ=2\na b=3") == ()


# ── take ─────────────────────────────────────────────────────────────────────

def test_take_hands_the_clone_config_by_stdin_and_names_only_safe_fields(z):
    z.host.on((SCRIPT,), Done(0, "take: ok\n", ""))
    started = _take(z, memory_mb=696, store_mb=136, probe_addr="169.254.88.66/26", probe_port=8789)
    got = z.result(started)
    assert got.done and got.ok and got.how == "take: ok", got
    (run,) = z.script_runs()
    assert run.argv == (SCRIPT, "--take") and run.timeout == Z.TAKE_S
    assert run.stdin == render_clone(_clone()).encode("utf-8"), run.stdin
    assert dict(run.env) == {**BASE_ENV, "GUEST_IF": "awg0", "GUEST_ADDR": "10.8.1.1/24", "GUEST_DNS": "10.8.1.1",
                             "GUEST_UPSTREAMS": "198.51.100.53", "GUEST_ADMIN": "10.8.1.2", "GUEST_EXTRA": "",
                             "GUEST_MEMORY_MB": "696", "GUEST_STORE_MB": "136", "GUEST_CHANNEL_PORT": "8789",
                             "GUEST_PROBE_ADDR": "169.254.88.66/26", "GUEST_PROBE_NET": "169.254.88.64/26",
                             "GUEST_PROBE_PORT": "8789"}, dict(run.env)
    assert KEY1 not in " ".join(run.argv) and not any(KEY1 in v for v in run.env.values()), "ключ клона вне ввода"


def test_take_without_optional_values_leaves_the_script_defaults(z):
    """Ни потолка, ни хранилища, ни порта канала, ни ответчика — этих ключей
    нет вовсе (умолчания скрипта), а GUEST_EXTRA пуст явно. Порт ответчика без
    его адреса не уходит."""
    assert z.result(_take(z, channel_port=None, probe_port=8789)).ok
    (run,) = z.script_runs()
    absent = {"GUEST_MEMORY_MB", "GUEST_STORE_MB", "GUEST_CHANNEL_PORT", "GUEST_PROBE_ADDR", "GUEST_PROBE_NET",
              "GUEST_PROBE_PORT"}
    assert not absent & set(run.env), dict(run.env)
    assert run.env["GUEST_EXTRA"] == "" and run.env["GUEST_DNS"] == "10.8.1.1"


def test_extra_clone_configs_are_private_files_laid_before_the_run(z):
    """Окно переезда профилей: конфиг второго интерфейса core кладёт в
    хранилище гостя (каталог 0700, файл 0600) до прогона — скрипт поднимает
    его по GUEST_EXTRA, где только имя и адрес."""
    extra = _clone(name="awg1", addr="10.8.7.1/24", port=51821, priv=KEY2, peers=(ClonePeer(PUB, None, "10.8.7.2"),))
    got = z.result(_take(z, extras=(extra,)))
    assert got.ok, got
    path = f"{Z.RUN_DIR}/awg/awg1.conf"
    kinds = [(e.kind, e.path or e.argv[:2]) for e in z.host.events]
    # каталог гостя — закладкой (ссылка на пути не проходит), владелец — пользователь гостя; общий ключ
    # сервера по пирам клона ложится рядом
    # сначала — работает ли гость (каталоги ему раздаются последним шагом подъёма)
    assert kinds == [("run", ("systemctl", "is-active")), ("mkdir", f"{Z.RUN_DIR}/awg"), ("place", path), ("place", f"{Z.RUN_DIR}/awg/{Z.PSK_NAME}"),
                     ("run", (SCRIPT, "--take"))], kinds
    mk = z.host.events[1]
    assert mk.mode == 0o700 and z.host.files[path].mode == 0o600
    assert z.host.events[2].owner == Z.guest_ids()
    assert z.host.files[path].data.decode() == render_clone(extra)
    assert KEY2 in z.host.files[path].data.decode() and KEY1 not in z.host.files[path].data.decode()
    run = z.script_runs()[0]
    assert run.env["GUEST_EXTRA"] == "awg1=10.8.7.1/24" and KEY2 not in run.stdin.decode(), dict(run.env)


@pytest.mark.parametrize("names", [("awg1", "awg1"), ("awg0",)], ids=["repeated", "same-as-clone"])
def test_extra_names_that_repeat_are_refused_before_any_file(z, names):
    extras = tuple(_clone(name=n, addr="10.8.7.1/24") for n in names)
    with pytest.raises(ApiError) as ei:
        _take(z, extras=extras)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "extras", "why": "names"}), ei.value
    assert z.host.events == [] and z.jobs._jobs == {}


def test_a_second_take_while_the_first_runs_is_busy(z):
    """Пока идёт `take`, второй — `busy{why: job}`: два скрипта зоны разом
    собрали бы её наполовину. После итога первого — снова можно."""
    go = threading.Event()
    z.host.on((SCRIPT,), lambda argv, stdin: (go.wait(5), Done(0, "take: ok", ""))[1])
    first = _take(z)
    try:
        with pytest.raises(ApiError) as ei:
            _take(z)
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "job", "kind": "zone"}), ei.value
    finally:
        go.set()
    assert z.result(first).ok
    assert z.result(_take(z)).ok and len(z.script_runs()) == 2


def test_a_failing_take_is_a_failed_job_with_the_tail(z):
    z.host.on((SCRIPT,), Done(1, "", "ОШИБКА: порт 51820 занят\n"))
    got = z.result(_take(z))
    assert got.done and not got.ok and "порт 51820 занят" in got.out, got


def test_a_hanging_take_is_a_failed_job_naming_its_time(z):
    z.host.on((SCRIPT,), ApiError("failed", {"cmd": "reserve-zone-setup.sh", "why": "timeout", "tail": ""}))
    got = z.result(_take(z))
    assert not got.ok and got.out == f"скрипт зоны --take не отработал за {int(Z.TAKE_S)} с", got


# ── пакеты зоны ──────────────────────────────────────────────────────────────

def test_install_tools_updates_the_lists_and_installs_without_questions(z):
    z.host.on(("apt-get",), Done(0, "Setting up dnsmasq", ""))
    got = z.result(z.zone.install_tools(("dnsmasq", "conntrack", "dnsmasq")))
    assert got.ok and got.kind == "apt" and got.how == "dnsmasq conntrack", got
    runs = z.runs()
    assert [r.argv for r in runs] == [("apt-get", "--version"), ("apt-get", "-q", "update"),
                                      ("apt-get", "-q", "-y", "--no-install-recommends", "install", "dnsmasq",
                                       "conntrack")], [r.argv for r in runs]
    assert [r.timeout for r in runs[1:]] == [Z.APT_UPDATE_S, Z.APT_S]
    assert all(dict(r.env) == {"DEBIAN_FRONTEND": "noninteractive"} for r in runs[1:]), [r.env for r in runs]


def test_install_tools_with_nothing_of_the_zone_is_refused_without_apt(z):
    with pytest.raises(ApiError) as ei:
        z.zone.install_tools(())
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "names", "why": "empty"}), ei.value
    assert z.host.events == []


def test_without_apt_get_install_tools_is_unavailable_with_the_word_apt(z):
    z.host.on(("apt-get",), ApiError("unavailable", {"cmd": "apt-get"}))
    with pytest.raises(ApiError) as ei:
        z.zone.install_tools(("dnsmasq",))
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "apt"}), ei.value
    assert z.jobs._jobs == {}, "задание заведено без apt-get"


@pytest.mark.parametrize("stuck, words", [(("apt-get", "-q", "update"), "apt-get update не отработал за 300 с"),
                                          (("apt-get", "-q", "-y"), "apt-get install не отработал за 900 с")])
def test_an_apt_step_out_of_time_names_its_own_deadline(z, stuck, words):
    """Отказ по сроку называет ту программу, которую сняли, и её срок: у
    обновления списков он втрое короче, чем у установки."""
    z.host.on(("apt-get",), Done(0, "", ""))
    z.host.on(stuck, ApiError("failed", {"cmd": "apt-get", "why": "timeout", "tail": ""}))
    got = z.result(z.zone.install_tools(("conntrack",)))
    assert not got.ok and got.how == "apt" and got.out == words, got


def test_a_failed_lists_update_does_not_stop_the_install(z):
    z.host.on(("apt-get", "-q", "update"), Done(100, "", "E: списки не скачались"))
    assert z.result(z.zone.install_tools(("conntrack",))).ok
    assert z.runs()[-1].argv[-1] == "conntrack"


@pytest.mark.parametrize("update_code, head", [(0, ""), (100, "списки пакетов не обновились (apt-get update) · ")])
def test_a_failed_install_is_a_failed_job_with_the_apt_tail(z, update_code, head):
    z.host.on(("apt-get", "-q", "update"), Done(update_code, "", ""))
    z.host.on(("apt-get", "-q", "-y"), Done(100, "Reading package lists...\n", "E: Unable to locate package conntrack\n"))
    got = z.result(z.zone.install_tools(("conntrack",)))
    assert not got.ok and got.how == "apt", got
    assert got.out.startswith("apt-get: " + head) and got.out.endswith("E: Unable to locate package conntrack"), got.out


def test_a_silent_failed_install_names_its_code(z):
    z.host.on(("apt-get", "-q", "-y"), Done(100, "", ""))
    assert z.result(z.zone.install_tools(("conntrack",))).out == "apt-get: код 100"


def test_a_second_install_while_the_first_runs_is_busy(z):
    go = threading.Event()
    z.host.on(("apt-get", "-q", "-y"), lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1])
    first = z.zone.install_tools(("dnsmasq",))
    try:
        with pytest.raises(ApiError) as ei:
            z.zone.install_tools(("conntrack",))
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "job", "kind": "apt"}), ei.value
    finally:
        go.set()
    assert z.result(first).ok


# ── юнит гостя ───────────────────────────────────────────────────────────────

def test_guest_start_clears_an_old_failure_and_starts(z):
    """Юнит гостя, упавший по кругу, systemd не стартует без reset-failed;
    отказ reset-failed (юнит не в failed) — не отказ."""
    z.host.on(("systemctl", "reset-failed"), Done(1, "", "not failed"))
    z.zone.guest_start()
    assert z.host.commands() == [("systemctl", "reset-failed", Z.GUEST_UNIT), ("systemctl", "start", Z.GUEST_UNIT)]


@pytest.mark.parametrize("verb, call", [("start", "guest_start"), ("stop", "guest_stop")])
def test_a_guest_unit_that_does_not_obey_is_failed_with_the_tail(z, verb, call):
    z.host.on(("systemctl", verb), Done(1, "", "Job for awg-bot-guest.service failed\n"))
    with pytest.raises(ApiError) as ei:
        getattr(z.zone, call)()
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", verb), ei.value
    assert "failed" in ei.value.data.get("tail", ""), ei.value


@pytest.mark.parametrize("answer, want", [(Done(0, "", ""), True), (Done(3, "", ""), False),
                                          (ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""}),
                                           False),
                                          (ApiError("unavailable", {"cmd": "systemctl"}), False)],
                         ids=["active", "inactive", "hang", "no-systemctl"])
def test_the_guest_unit_liveness_is_is_active_and_silence_is_not_alive(z, answer, want):
    z.host.on(("systemctl", "is-active"), answer)
    assert z.zone.guest_active() is want
    assert z.host.commands() == [("systemctl", "is-active", "--quiet", Z.GUEST_UNIT)]


# ── провод и класс `open` ────────────────────────────────────────────────────

ZONE_OPS = {"plan", "status", "shell", "store_mount", "take", "serve", "relay", "relay_flush", "teardown", "wipe",
            "guest_mem", "install_tools", "guest_start", "guest_stop", "guest_active",
            "quo_status", "quo_up", "quo_down", "quo_wipe", "iface_show", "link_del",
            "open_start", "open_send", "open_state", "open_stop", "webhook_cert", "guest_put"}


def _link(tmp_path, host, client="agent"):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return ip


def test_the_zone_contract_has_exactly_these_operations():
    assert set(ops_of(zone_api.Api, "zone")) == ZONE_OPS


@pytest.mark.parametrize("client", ["agent", "open", "cli", "guest"])
def test_each_class_sees_only_its_zone_operations(tmp_path, client):
    """Процесс открытия (класс `open`) обрабатывает данные второй стороны:
    ему — ровно хранилище, клон, старт гостя и ожидание задания; агенту — всё;
    терминалу и гостю — ничего. Не открытое — `unknown_op`, как
    несуществующее."""
    host = FakeHost(scripts=(SCRIPTS,))
    ip = _link(tmp_path, host, client)
    seen = set()
    for op in sorted({f"zone.{n}" for n in ZONE_OPS} | {"job.wait", "job.running"}):
        try:
            ip.call(op, {})
            seen.add(op)
        except RemoteError as e:
            if e.name != "unknown_op":
                seen.add(op)
    want = {"agent": {f"zone.{n}" for n in ZONE_OPS} | {"job.wait", "job.running"},
            "open": {"zone.store_mount", "zone.take", "zone.webhook_cert", "zone.guest_put", "job.wait"},
            "cli": set(), "guest": set()}[client]
    assert seen == want, sorted(seen ^ want)


def test_the_opening_process_raises_the_zone_over_the_wire(tmp_path):
    """Путь процесса открытия целиком его классом: хранилище, клон заданием,
    ожидание итога; гостя запускает сам скрипт в `--take` — старта юнита у
    класса `open` нет."""
    host = FakeHost(scripts=(SCRIPTS,))
    host.on((SCRIPT,), Done(0, "ok", ""))
    ip = _link(tmp_path, host, "open")
    zone, job = remote(zone_api.Api, "zone", ip), remote(job_api.Api, "job", ip)
    assert zone.store_mount(NETS, 64).ok
    started = zone.take(NETS, _clone(), (), (), (), (), None, None, None, 0, 0)
    assert job.wait(started.job, 5).ok
    with pytest.raises(RemoteError) as ei:
        zone.guest_start()
    assert ei.value.name == "unknown_op"
    assert [c[:2] for c in host.commands()] == [(SCRIPT, "--store"), ("systemctl", "is-active"), (SCRIPT, "--take")]


def test_a_clone_key_that_is_not_a_key_is_refused_on_the_wire(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    zone = remote(zone_api.Api, "zone", _link(tmp_path, host))
    with pytest.raises(ValueError):
        zone.take(NETS, _clone(priv="DUMMY\nPostUp = id"), (), (), (), (), None, None, None, 0, 0)
    assert host.events == []


# ── фасад агента: infra/rsvzone.py поверх core ───────────────────────────────

@pytest.fixture()
def core(core_inproc):
    """Core прежнего процесса (LocalCore): скрипт зоны отвечает «ok», прогоны видны."""
    core_inproc.host.on((SCRIPT,), Done(0, "ok\n", ""))
    return core_inproc


def _zone_runs(core):
    return [e for e in core.host.events if e.kind == "run" and e.argv[0] == SCRIPT]


def test_the_facade_take_waits_for_the_job_by_polling(core, monkeypatch):
    """`take` дольше класса «скрипт»: фасад получает номер задания и опрашивает
    `job.wait`, пока не придёт итог, — и отдаёт вывод скрипта."""
    monkeypatch.setattr(rsvzone, "JOB_POLL_S", 0)
    go = threading.Event()
    core.host.on((SCRIPT, "--take"), lambda argv, stdin: (go.wait(5), Done(0, "take: ok\n", ""))[1])
    threading.Timer(0.3, go.set).start()
    iface = {"name": "awg0", "addr": "10.8.1.1/24", "port": 51820, "priv": KEY1, "obf": {"Jc": "4"},
             "peers": [{"pub": PUB, "psk": "", "ip": "10.8.1.2"}]}
    assert rsvzone.take(rsvzone.clone_of(iface), dns=["10.8.1.1"], upstreams=[], admin=[]) == "take: ok"
    assert core.calls.count("job.wait") > 1, f"итог не ждали опросом: {core.calls}"
    assert core.calls[0] == "zone.take"


def test_the_facade_stops_polling_a_job_that_never_ends(core, monkeypatch):
    """У опроса общий предел: задание, которое не кончается, фасад ждёт не
    вечно — `ZoneError` со сроком; каждый опрос занимает соединение с core."""
    monkeypatch.setattr(rsvzone, "JOB_POLL_S", 0)
    monkeypatch.setattr(rsvzone, "TAKE_TOTAL_S", 0)
    go = threading.Event()
    core.host.on((SCRIPT, "--take"), lambda argv, stdin: (go.wait(5), Done(0, "take: ok\n", ""))[1])
    iface = {"name": "awg0", "addr": "10.8.1.1/24", "port": 51820, "priv": KEY1, "peers": []}
    try:
        with pytest.raises(rsvzone.ZoneError, match="задание не закончилось за 0 мин"):
            rsvzone.take(rsvzone.clone_of(iface), dns=[], upstreams=[], admin=[])
        assert core.calls.count("job.wait") == 1, core.calls
    finally:
        go.set()


def test_the_facade_take_failure_is_a_zone_error_with_four_last_lines(core):
    core.host.on((SCRIPT, "--take"), Done(1, "1\n2\n3\n", "4\nОШИБКА: клон не создался\n"))
    iface = {"name": "awg0", "addr": "10.8.1.1/24", "port": 51820, "priv": KEY1, "peers": []}
    with pytest.raises(rsvzone.ZoneError) as ei:
        rsvzone.take(rsvzone.clone_of(iface), dns=[], upstreams=[], admin=[])
    assert str(ei.value).splitlines() == ["2", "3", "4", "ОШИБКА: клон не создался"], str(ei.value)


def test_the_facade_take_busy_is_a_zone_error_without_a_second_run(core, monkeypatch):
    go = threading.Event()
    core.host.on((SCRIPT, "--take"), lambda argv, stdin: (go.wait(5), Done(0, "ok", ""))[1])
    iface = {"name": "awg0", "addr": "10.8.1.1/24", "port": 51820, "priv": KEY1, "peers": []}
    zone = coreclient.zone()
    first = zone.take(rsvzone._nets(), rsvzone.clone_of(iface), (), (), (), (), None, None, None, 0, 0)
    try:
        with pytest.raises(rsvzone.ZoneError, match=r"служба хоста занята \(job\)") as ei:
            rsvzone.take(rsvzone.clone_of(iface), dns=[], upstreams=[], admin=[])
        assert (ei.value.code, ei.value.why) == ("busy", "job"), ei.value
    finally:
        go.set()
    assert coreclient.job().wait(first.job, 5).ok and len(_zone_runs(core)) == 1


def test_the_facade_plan_and_status_are_dicts_and_a_refusal_is_an_error_entry(core):
    core.host.on((SCRIPT, "--plan"), Done(0, "store=tmpfs-noswap\nwebhook_port=443\n", ""))
    assert rsvzone.plan() == {"store": "tmpfs-noswap", "webhook_port": "443"}
    core.host.on((SCRIPT, "--status"), Done(1, "", "ОШИБКА: нет netns\n"))
    st = rsvzone.status()
    assert list(st) == ["error"] and "нет netns" in st["error"], st


def test_the_guest_instance_never_reaches_core(core, monkeypatch):
    """Гостевой экземпляр (бот второй стороны в зоне резерва) зоной хоста не
    управляет: ни одной операции core, отказ словами."""
    monkeypatch.setattr(config, "GUEST", True)
    asked = []
    monkeypatch.setattr(coreclient, "zone", lambda: asked.append("zone") or (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(coreclient, "job", lambda: asked.append("job") or (_ for _ in ()).throw(AssertionError))
    raising = [lambda: rsvzone.run("--wipe"), rsvzone.shell, rsvzone.store, lambda: rsvzone.serve(443),
               lambda: rsvzone.relay("203.0.113.5:45877"), rsvzone.relay_flush, rsvzone.teardown, rsvzone.wipe,
               lambda: rsvzone.guest_mem(300),
               lambda: rsvzone.take(_clone(), dns=[], upstreams=[], admin=[])]
    for call in raising:
        with pytest.raises(rsvzone.ZoneError, match="гостевой"):
            call()
    assert "гостевой" in rsvzone.plan()["error"] and "гостевой" in rsvzone.status()["error"]
    assert _install_tools(["dnsmasq"]) == "" and rsvzone.guest_unit_active() is False
    assert rsvzone.guest_start()[0] is False and rsvzone.guest_stop()[0] is False
    assert asked == [] and core.calls == [] and core.host.events == [], "гость дошёл до core"


def test_the_jobs_registry_is_shared_by_the_whole_core(tmp_path):
    """Задание, начатое операцией зоны, видно чтению `job.running` того же core:
    реестр один, иначе `job.wait` не нашёл бы номер."""
    host = FakeHost(scripts=(SCRIPTS,))
    go = threading.Event()
    host.on((SCRIPT,), lambda argv, stdin: (go.wait(5), Done(0, "", ""))[1])
    ip = _link(tmp_path, host)
    started = remote(zone_api.Api, "zone", ip).take(NETS, _clone(), (), (), (), (), None, None, None, 0, 0)
    try:
        running = remote(job_api.Api, "job", ip).running()
        assert [j.id for j in running] == [started.job] and running[0].kind == "zone", running
    finally:
        go.set()
    assert J.KEEP_S == 3600.0


# ── зонды кворума: `zone.quo_*` (служба хоста, `core/zone/quo`) ────────────────
#
# Цена ошибки: закрытый ключ зонда в аргументах или окружении программы — виден в
# `ps`; файл конфига, читаемый не только root или оставшийся после отказа, —
# ключ лежит на диске; параметр протокола или Endpoint с переводом строки —
# лишняя директива в конфиге, который awg-quick исполнит от root; каталог
# конфигов не по роли — стирание чистит не тот каталог; отказ, принятый за
# успех, — голоса нет, а агент считает зонд поднятым.

QSTATE = "/var/lib/awg-core"
QENV = Z.QuoEnv("server", 8789)   # type: ignore[arg-type]
QKEY = "Q" * 43 + "="                           # закрытый ключ зонда (DUMMY по форме)
QDIR = Z.QUO_DIRS["server"]
QNSP = f"/run/netns/{Z.QUO_NS}"


def _probe(**kw):
    from awgbot.core.zone.model import Probe
    args = dict(addr="169.254.88.5", priv=QKEY, opts=(Opt("Jc", "4"), Opt("H1", "100-200")), peer_pub=PUB, psk=PSK,
                allowed="169.254.88.1", endpoint="203.0.113.5:51820")
    args.update(kw)
    return Probe(**args)   # type: ignore[arg-type]


def _world(zn, **kw):
    from tests.quokit import QuoWorld
    return QuoWorld(zn.host, **kw)


def test_the_probe_config_is_the_server_text_with_the_preshared_key():
    """Текст конфига зонда — ровно тот, что собирает сервер: свой адрес /32,
    ключ, параметры протокола второй стороны, один пир-ответчик /32."""
    text = Z.render_probe(_probe())
    assert text == (f"[Interface]\nAddress = 169.254.88.5/32\nPrivateKey = {QKEY}\nJc = 4\nH1 = 100-200\n\n"
                    f"[Peer]\nPublicKey = {PUB}\nPresharedKey = {PSK}\nAllowedIPs = 169.254.88.1/32\n"
                    f"Endpoint = 203.0.113.5:51820\n"), text


def test_the_probe_config_without_psk_and_options_has_no_such_lines():
    text = Z.render_probe(_probe(psk=None, opts=()))
    assert text == (f"[Interface]\nAddress = 169.254.88.5/32\nPrivateKey = {QKEY}\n\n"
                    f"[Peer]\nPublicKey = {PUB}\nAllowedIPs = 169.254.88.1/32\nEndpoint = 203.0.113.5:51820\n"), text
    assert "PresharedKey" not in text and "PostUp" not in text and "Table" not in text


@pytest.mark.parametrize("endpoint", ["vps.example.org:443", "203.0.113.5:65535", "[2001:db8::1]:51820", "a:1"])
def test_endpoint_forms_that_the_client_knows_are_accepted(endpoint):
    assert Z.render_probe(_probe(endpoint=endpoint)).endswith(f"Endpoint = {endpoint}\n")


@pytest.mark.parametrize("endpoint", ["203.0.113.5", "203.0.113.5:0", "203.0.113.5:65536", "203.0.113.5:443\nPostUp = id",
                                      "203.0.113.5:443 x", "-vps.example.org:443", "[2001:db8::1]", "2001:db8::1:443",
                                      "203.0.113.5:443;reboot", ""],
                         ids=["no-port", "port-0", "port-65536", "newline", "space", "dash-first", "v6-no-port",
                              "v6-no-brackets", "semicolon", "empty"])
def test_a_probe_endpoint_out_of_shape_is_refused_before_any_file(z, endpoint):
    """Endpoint ложится строкой в конфиг: перевод строки дал бы директиву,
    чужая форма — интерфейс без второй стороны. Отказ — до каталога, файла и
    скрипта."""
    with pytest.raises(ApiError) as ei:
        z.zone.quo_up(QENV, "awgqah", _probe(endpoint=endpoint), None)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "probe.endpoint", "why": "shape"}), ei.value
    assert z.host.events == [], "файл или прогон при Endpoint не по форме"


@pytest.mark.parametrize("opt, path", [(Opt("Jc", "4\nPostUp = id"), "probe.opts.Jc"), (Opt("Jc", "4 5"), "probe.opts.Jc"),
                                       (Opt("H1", "1-"), "probe.opts.H1"), (Opt("PostUp", "1"), "probe.opts.PostUp"),
                                       (Opt("DNS", "1"), "probe.opts.DNS"), (Opt("Jc", ""), "probe.opts.Jc"),
                                       (Opt("ListenPort", "1"), "probe.opts.ListenPo")],
                         ids=["newline", "space", "half-range", "postup", "dns", "empty", "listen-port"])
def test_a_probe_option_out_of_shape_is_refused_before_any_file(z, opt, path):
    """Параметр протокола зонда — только известный ключ с числом или
    диапазоном; имя в отказе — не длиннее восьми знаков."""
    with pytest.raises(ApiError) as ei:
        z.zone.quo_up(QENV, "awgqah", _probe(opts=(Opt("Jc", "4"), opt)), None)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": path, "why": "shape"}), ei.value
    assert z.host.events == []


@pytest.mark.parametrize("call, limit", [
    (lambda zn: zn.quo_status(QENV), Z.READ_S),
    (lambda zn: zn.quo_up(QENV, "awgqah", _probe(), None), Z.SCRIPT_S),
    (lambda zn: zn.quo_down(QENV, "awgqar"), Z.SCRIPT_S),
    (lambda zn: zn.quo_wipe(QENV), Z.SCRIPT_S),
], ids=["status", "up", "down", "wipe"])
def test_each_probe_operation_runs_in_the_probe_namespace_within_its_time(z, call, limit):
    """Операция зондов — программы хоста в пространстве зондов роли, без окружения
    и без скрипта; срок первой программы — срок операции (класс договора), у
    следующих — остаток."""
    _world(z)
    z.host.files[QNSP] = File(b"", 0o644)
    call(z.zone)
    runs = z.runs()
    assert runs and limit - 1 < runs[0].timeout <= limit and all(0 < r.timeout <= limit for r in runs), \
        [r.timeout for r in runs]
    assert all(dict(r.env) == {} for r in runs), "окружение у программ зондов"
    assert not z.script_runs() and not any("/" in r.argv[0] for r in runs), "операция зондов ушла в скрипт"
    assert any(r.argv[:4] == ("ip", "netns", "exec", Z.QUO_NS) for r in runs), [r.argv for r in runs]


def test_up_keeps_the_key_only_in_the_private_files_of_the_role_directory(z):
    """Ключ зонда — только в конфиге каталога роли (0600, каталог 0700) и во
    временном `.<имя>.setconf` на время `awg setconf`; в аргументах, окружении и
    каталоге core его нет."""
    world = _world(z)
    got = z.zone.quo_up(QENV, "awgqah", _probe(), None)
    assert got == Script(True, "up: ok", "up: ok"), got
    assert z.host.files[f"{QDIR}/awgqah.conf"].data.decode() == Z.render_probe(_probe())
    assert z.host.files[f"{QDIR}/awgqah.conf"].mode == 0o600 and z.host.dir_modes[QDIR] == 0o700
    keyed = [e.path for e in z.host.events if e.kind == "write" and QKEY.encode() in (e.data or b"")]
    assert keyed == [f"{QDIR}/awgqah.conf", f"{QDIR}/.awgqah.setconf"], keyed
    assert f"{QDIR}/.awgqah.setconf" not in z.host.files, "временный файл с ключом остался"
    assert not any(p.startswith(QSTATE + "/") for p in z.host.files), "ключ зонда в каталоге core"
    assert not any(QKEY in " ".join(e.argv) or any(QKEY in v for v in e.env.values()) for e in z.runs()), \
        "ключ зонда вне файла"
    assert world.links() == ["awgqah"]


@pytest.mark.parametrize("answer", [None, "unavailable"], ids=["code-2", "cannot-start"])
def test_no_key_file_stays_after_a_failed_up(z, answer):
    from tests.shkit import rule
    _world(z, rules=(rule("ip link add *", rc=2),))
    if answer:
        z.host.on(("ip", "link", "add"), ApiError(answer, {"cmd": "ip"}))
    got = z.zone.quo_up(QENV, "awgqah", _probe(), None)
    assert not got.ok and got.how == "" and got.out.endswith("ОШИБКА: интерфейс зонда awgqah не поднялся"), got
    assert not any(QKEY.encode() in f.data for f in z.host.files.values()), "после отказа файл с ключом зонда остался"


def test_the_port_parameter_wins_over_the_port_of_the_environment(z):
    """Порт ответчика той линии (правило выхода таблицы зондов) — параметром;
    не назван — свой порт роли."""
    world = _world(z)
    z.zone.quo_up(QENV, "awgqah", _probe(), 9911)
    assert z.host.files[f"{QDIR}/awgqah.port"].data == b"9911\n"
    z.zone.quo_up(QENV, "awgqbr", _probe(allowed="169.254.88.2"), None)
    assert z.host.files[f"{QDIR}/awgqbr.port"].data == b"8789\n"
    assert "udp dport { 8789, 9911 }" in world.tables()[-1], world.tables()[-1]


@pytest.mark.parametrize("role, want", [("server", Z.QUO_DIRS["server"]), ("gateway", Z.QUO_DIRS["gateway"])])
def test_the_probe_directory_is_a_core_constant_by_role_not_an_argument(z, role, want):
    """Стирание чистит каталог конфигов: агент каталога не называет (запись в
    произвольный путь ему не положена) — core берёт свой по роли (`QUO_CONF_DIR`
    окружения процесса — только переопределение стенда)."""
    _world(z)
    z.zone.quo_wipe(Z.QuoEnv(role, 8789))   # type: ignore[arg-type]
    assert [e.path for e in z.host.events if e.kind == "rmdir"] == [want]
    assert want.startswith("/") and ".." not in want


def test_a_role_out_of_the_list_is_refused_on_the_wire_before_the_host(tmp_path, z):
    from awgbot.proto.client import remote
    from awgbot.core.zone import api as zone_api
    stub = remote(zone_api.Api, "zone", _link(tmp_path, z.host))
    with pytest.raises(ValueError):
        stub.quo_wipe(Z.QuoEnv("client", 8789))   # type: ignore[arg-type]
    assert z.host.commands() == []


def test_probes_need_no_scripts_directory():
    """Зонды — у службы хоста целиком: без каталога скриптов поставки они работают,
    а операции зоны по-прежнему отказывают."""
    zn = _Zone(scripts=None)
    _world(zn)
    assert zn.zone.quo_up(QENV, "awgqah", _probe(), None).ok
    assert zn.zone.quo_status(QENV)[0] == KvLine("ns", "present")
    assert zn.zone.quo_down(QENV, "awgqah").ok and zn.zone.quo_wipe(QENV).ok
    with pytest.raises(ApiError) as ei:
        zn.zone.plan(NETS)
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"}), ei.value


def test_probe_status_is_key_value_lines(z):
    import time
    from tests.shkit import rule
    _world(z, links=("awgqah", "awgqar", "eth0"),
           rules=(rule("awg show awgqah latest-handshakes", out=f"{PUB}\t{int(time.time()) - 37}\n"),))
    z.host.files[QNSP] = File(b"", 0o644)
    got = z.zone.quo_status(QENV)
    assert got[:2] == (KvLine("ns", "present"), KvLine("ifaces", "awgqah awgqar")), got
    kv = {ln.key: ln.value for ln in got}
    assert kv["hs_awgqar"] == "never" and 37 <= int(kv["hs_awgqah"]) <= 40 and kv["conf_awgqah"] == "absent", kv


def test_a_hanging_probe_status_is_refused_with_the_tail(z):
    z.host.files[QNSP] = File(b"", 0o644)
    z.host.on(("ip",), ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""}))
    with pytest.raises(ApiError) as ei:
        z.zone.quo_status(QENV)
    assert (ei.value.name, ei.value.data.get("cmd"), ei.value.data.get("why")) == ("failed", "quorum-probe-setup.sh",
                                                                                    "script"), ei.value
    assert ei.value.data.get("tail") == f"скрипт зондов --status не отработал за {int(Z.READ_S)} с", ei.value


def test_a_failing_probe_operation_is_not_ok_with_the_output_tail(z):
    from tests.shkit import rule
    _world(z, rules=(rule("nft -f -", rc=1, out="a\n", err="Error: syntax\n"),))
    z.host.files[QNSP] = File(b"", 0o644)
    got = z.zone.quo_down(QENV, "awgqah")
    assert got.ok is False and got.how == "" and got.out.endswith("ОШИБКА: nft отверг таблицу awg-quo"), got
    assert got.out.startswith("a\n"), "вывод программ — до ошибок, как у прежнего скрипта"


@pytest.mark.parametrize("call, mode", [(lambda zn: zn.quo_up(QENV, "awgqah", _probe(), None), "--up"),
                                        (lambda zn: zn.quo_down(QENV, "awgqah"), "--down"),
                                        (lambda zn: zn.quo_wipe(QENV), "--wipe")], ids=["up", "down", "wipe"])
def test_a_hanging_probe_operation_is_a_result_naming_the_probes_mode_and_time(z, call, mode):
    _world(z)
    z.host.files[QNSP] = File(b"", 0o644)
    z.host.on(("ip", "netns", "exec"), ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""}))
    got = call(z.zone)
    assert got == Script(False, "", f"скрипт зондов {mode} не отработал за {int(Z.SCRIPT_S)} с"), got


def test_warnings_of_a_successful_probe_mode_go_to_the_core_journal_as_probes(z, caplog):
    from tests.shkit import rule
    caplog.set_level(logging.DEBUG, logger="awgbot.core")
    _world(z, rules=(rule("nft -f -", out="ВНИМАНИЕ: правило выхода не встало\n", times=1),
                     rule("nft -f -", rc=1, out="ВНИМАНИЕ: что-то\n")))
    z.zone.quo_up(QENV, "awgqah", _probe(), None)
    warns = [r.getMessage() for r in caplog.records if r.name == "awgbot.core" and r.levelno == logging.WARNING]
    assert warns == ["зонды --up: ВНИМАНИЕ: правило выхода не встало"], warns
    caplog.clear()
    assert not z.zone.quo_down(QENV, "awgqah").ok
    assert not [r for r in caplog.records if r.levelno == logging.WARNING], "предупреждение при отказе"


def test_the_probe_operations_fit_their_classes():
    """Состояние — чтение класса «применение», подъём, снятие и стирание —
    действия класса «скрипт»; срок операции короче класса, ответ с итогом
    успевает уйти."""
    ops = ops_of(zone_api.Api, "zone")
    assert kind_of(ops["quo_status"]) == "read" and time_ms(ops["quo_status"]) == timeouts.CLASS_MS["apply"]
    for n in ("quo_up", "quo_down", "quo_wipe"):
        assert kind_of(ops[n]) != "read" and time_ms(ops[n]) == timeouts.CLASS_MS["script"], n
    assert Z.READ_S * 1000 < timeouts.CLASS_MS["apply"] and Z.SCRIPT_S * 1000 < timeouts.CLASS_MS["script"]


def test_two_probes_raised_at_once_each_keep_their_own_config(z):
    """Агент может поднимать зонды разных линий разом (пул исполнителя core
    многопоточный): у каждого подъёма свой временный интерфейс у хоста и свой
    конфиг для `awg setconf`, соседний подъём их не трогает."""
    world = _world(z)
    first_in, go = threading.Event(), threading.Event()
    seen: dict = {}

    def setconf(argv, stdin):
        name = "awgqah" if not first_in.is_set() else "awgqbr"
        if name == "awgqah":
            first_in.set()
            go.wait(5)
        f = z.host.files.get(argv[3])
        seen[name] = (argv[2], f.data.decode() if f else None)
        return world._answer(argv, stdin)
    z.host.on(("awg", "setconf"), setconf)
    a, b = _probe(addr="169.254.88.5"), _probe(addr="169.254.88.9", allowed="169.254.88.2")
    t = threading.Thread(target=z.zone.quo_up, args=(QENV, "awgqah", a, None))
    t.start()
    assert first_in.wait(5)
    try:
        assert z.zone.quo_up(QENV, "awgqbr", b, None).ok
    finally:
        go.set()
        t.join(5)
    from awgbot.core.zone.quo.conf import for_setconf
    assert seen["awgqah"][1] == for_setconf(Z.render_probe(a)) and seen["awgqbr"][1] == for_setconf(Z.render_probe(b)), \
        f"конфиг зонда подменён соседним подъёмом: {seen}"
    assert seen["awgqah"][0] != seen["awgqbr"][0], "два подъёма — одно временное имя интерфейса"
    assert world.links() == ["awgqah", "awgqbr"]


def test_probes_go_over_the_wire_for_the_agent(tmp_path):
    """Путь агента целиком: зонд параметрами по проводу, итог — `Script`,
    чтение — строки."""
    from tests.quokit import QuoWorld
    host = FakeHost(scripts=(SCRIPTS,))
    QuoWorld(host)
    zone = remote(zone_api.Api, "zone", _link(tmp_path, host))
    assert zone.quo_up(QENV, "awgqah", _probe(), 9911) == Script(True, "up: ok", "up: ok")
    assert zone.quo_up(QENV, "awgqah", _probe(psk=None, opts=()), None).ok
    assert zone.quo_status(QENV)[:2] == (KvLine("ns", "present"), KvLine("ifaces", "awgqah"))


@pytest.mark.parametrize("bad", [dict(priv="DUMMY\nPostUp = id"), dict(peer_pub="DUMMY"), dict(addr="169.254.88.5/32")],
                         ids=["priv", "peer-pub", "addr-with-mask"])
def test_a_probe_out_of_its_types_is_refused_on_the_wire(tmp_path, bad):
    host = FakeHost(scripts=(SCRIPTS,))
    zone = remote(zone_api.Api, "zone", _link(tmp_path, host))
    with pytest.raises(ValueError):
        zone.quo_up(QENV, "awgqah", _probe(**bad), None)
    assert host.events == []


def test_the_opening_process_cannot_touch_the_probes(tmp_path):
    """Процесс открытия обрабатывает данные второй стороны: зонды кворума ему
    не открыты — `unknown_op`, на хосте ничего."""
    host = FakeHost(scripts=(SCRIPTS,))
    ip = _link(tmp_path, host, "open")
    for op in ("quo_status", "quo_up", "quo_down", "quo_wipe"):
        with pytest.raises(RemoteError) as ei:
            ip.call(f"zone.{op}", {})
        assert ei.value.name == "unknown_op", (op, ei.value)
    assert host.events == []


# ── уборка конфигов зондов на старте core ───────────────────────────────────

def test_sweep_removes_only_the_probe_confs_of_the_previous_process(z):
    """Обрыв core посреди прогона зонда оставляет конфиг с закрытым ключом
    (`probe-*.conf`) в каталоге core: старт убирает их, прочие файлы каталога
    и файлы вне него — нет."""
    tmp = "/var/lib/awg-core/zone"
    for p in (f"{tmp}/probe-awgq1-ab12cd34.conf", f"{tmp}/probe-awgq2-00ff00ff.conf", f"{tmp}/probe-x.txt",
              f"{tmp}/clone.conf", "/var/lib/awg-core/probe-awgq1-1.conf"):
        z.host.files[p] = File(b"PrivateKey = DUMMY\n", 0o600)
    z.zone.sweep()
    assert sorted(p for p in z.host.files) == sorted([f"{tmp}/probe-x.txt", f"{tmp}/clone.conf",
                                                      "/var/lib/awg-core/probe-awgq1-1.conf"]), sorted(z.host.files)


def test_sweep_without_the_directory_or_with_a_failing_remove_is_quiet(z, monkeypatch):
    """Каталога нет — ничего; удаление отказало — старт core не падает."""
    z.zone.sweep()
    assert z.host.events == []
    z.host.files["/var/lib/awg-core/zone/probe-a-1.conf"] = File(b"", 0o600)

    def broken(path):
        raise OSError(30, "Read-only file system")
    monkeypatch.setattr(z.host, "remove", broken)
    z.zone.sweep()
