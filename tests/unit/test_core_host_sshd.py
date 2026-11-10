"""core: порт sshd хоста (`core/host/`) — чтения по факту (`ss`, `sshd -T`,
владелец конфига, база OMV) и смена порта заданием с откатом.

Хост — подставной (`FakeHost` и `SshdHost` за ним): конфиги — файлы в его
памяти, программы — его ответы, видно каждую команду, её срок и каждую запись.

Цена ошибки:
- отказ или срок программы чтения принят за пустой ответ — «sshd ничего не
  слушает», и фильтр уходит с порта, на который приходит вход;
- сокет чужого процесса с именем sshd принят за порт sshd — фильтр открыт не там;
- чужой владелец конфига не узнан — порт сменён в файле, который OMV перепишет;
- провал после записи оставил файлы новыми — sshd при следующей перезагрузке
  встаёт на порту, которого не ждут ни фильтр, ни человек;
- второй `Port` в drop-in'е не погашен — sshd слушает оба порта;
- права конфига сменились при подмене;
- две смены порта разом — перемешанные файлы и два перезапуска.
"""
from __future__ import annotations

import errno
import threading

import pytest

from awgbot.core.host import api as host_api
from awgbot.core.host import sshd as S
from awgbot.core.host.model import OUR_HEAD, PORT_PUT_HOWS, PORT_PUT_S, SshdOwner
from awgbot.core.host.sshd import Sshd
from awgbot.core.job import api as job_api
from awgbot.core.os.host import Done
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import PROGRAMS
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import SSHD_DROPINS, SSHD_MAIN, SSHD_PID, SSHD_SOCKET_DROPIN, FakeHost, File, SshdHost, core_over

pytestmark = pytest.mark.unit

CLOUD = f"{SSHD_DROPINS}/10-cloud.conf"
TIMEOUT = {"why": "timeout", "tail": ""}


class _Clock:
    """Часы модуля: сон двигает время — ожидание слушателя кончается за считанные проходы."""

    def __init__(self):
        self.now, self.slept = 1000.0, 0.0

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.now += s
        self.slept += s


class _M:
    """Модуль над подставным хостом: главный файл с `Port 22` и drop-in с `Port 22`."""

    def __init__(self, **kw):
        self.host = FakeHost()
        self.kit = SshdHost(self.host, **kw)
        self.kit.put("10-cloud.conf", "Port 22\nPasswordAuthentication no\n")
        self.kit.listening = [22] if not kw.get("socket") else self.kit.listening
        self.jobs = Jobs()
        self.clock = _Clock()
        self.sshd = Sshd(self.host, self.jobs, clock=self.clock.monotonic, sleep=self.clock.sleep)

    def snap(self):
        return {p: (f.data, f.mode) for p, f in self.host.files.items()}

    def fail_write(self, path, times=1):
        """Запись `path` отказывает `times` раз (диск полон), дальше — как обычно."""
        real, left = self.host.write, [times]

        def write(p, data, *, mode=0o600):
            if p == path and left[0] > 0:
                left[0] -= 1
                raise OSError(errno.ENOSPC, "No space left on device", p)
            real(p, data, mode=mode)
        self.host.write = write

    def restarts(self):
        return self.kit.runs("systemctl", "restart")


@pytest.fixture()
def m():
    return _M()


# ── текст конфига ────────────────────────────────────────────────────────────

def test_primary_replaces_first_port_and_mutes_the_rest():
    src = "Include /etc/ssh/sshd_config.d/*.conf\nPort 22\nPort 2200\nPermitRootLogin no\n"
    out = S.rewrite_port(src, 2222, primary=True)
    lines = out.splitlines()
    head = len(OUR_HEAD.splitlines())
    assert lines[:head] == OUR_HEAD.splitlines(), "своя шапка — другим инструментам и человеку"
    assert lines[head + 1] == "Port 2222"
    assert lines[head + 2].startswith("# Port 2200") and "awg-bot" in lines[head + 2]
    assert lines[head + 3] == "PermitRootLogin no" and out.endswith("\n")
    assert S.rewrite_port(out, 2222, primary=True) == out, "повторный проход ничего не меняет (шапка одна)"


def test_primary_uses_the_commented_default_line():
    """Дистрибутивный sshd_config держит `#Port 22` как документацию —
    раскомментировать её естественнее, чем плодить вторую строку."""
    src = "#Port 22\n#AddressFamily any\n"
    assert S.rewrite_port(src, 2222, primary=True) == OUR_HEAD + "Port 2222\n#AddressFamily any\n"


def test_primary_without_any_port_inserts_after_include():
    """Include в Debian стоит первым; наш Port должен идти ПОСЛЕ него, иначе
    drop-in с портом добавил бы второй слушающий порт."""
    src = "# comment\nInclude /etc/ssh/sshd_config.d/*.conf\nPermitRootLogin no\n"
    out = S.rewrite_port(src, 2222, primary=True)
    assert out.splitlines()[3:] == ["# comment", "Include /etc/ssh/sshd_config.d/*.conf",
                                    "Port 2222", "PermitRootLogin no"]
    assert S.rewrite_port("", 2222, primary=True) == OUR_HEAD + "Port 2222\n"


def test_dropin_only_mutes_ports():
    src = "  Port 2200\nX11Forwarding no\n"
    out = S.rewrite_port(src, 2222, primary=False)
    assert out.splitlines()[0].startswith("  # Port 2200") and "Port 2222" not in out
    assert "managed by awg-bot" not in out, "шапка — только в главном файле"
    assert S.rewrite_port("X11Forwarding no\n", 2222, primary=False) == "X11Forwarding no\n"


# ── договор и перечень программ ──────────────────────────────────────────────

def test_the_contract_has_exactly_these_operations_and_the_executor_knows_the_programs():
    ops = ops_of(host_api.Api, "host")
    assert set(ops) == {"port_busy", "sshd_effective", "sshd_listening", "sshd_owner", "omv_firewall_rules",
                        "sshd_port_put", "smart", "throttled", "awg_module", "awg_prune"}
    assert {n for n, fn in ops.items() if kind_of(fn) == "act"} == {"sshd_port_put", "awg_prune"}
    assert {"ss", "sshd", "systemctl", "omv-confdbadm"} <= PROGRAMS
    assert time_ms(ops["port_busy"]) > S.READ_S * 1000
    for name in ("sshd_effective", "sshd_owner", "omv_firewall_rules"):   # `sshd -T` и база OMV — секунды: класс «применение»
        assert time_ms(ops[name]) > S.SLOW_S * 1000, name
    assert time_ms(ops["sshd_listening"]) > 3 * S.LISTEN_S * 1000, "три программы подряд не влезают в класс"


def test_the_job_ceiling_covers_the_worst_path_with_the_rollback():
    forward = 3 * S.RUN_S + S.RUN_S + 2 * S.RESTART_S + S.LISTEN_WAIT_S + S.RUN_S
    back = S.RUN_S + 2 * S.RESTART_S
    assert (S.RUN_S, S.RESTART_S) == (20.0, 60.0), "сроки программ смены порта — прежние"
    assert forward + back <= PORT_PUT_S


# ── занят ли порт ────────────────────────────────────────────────────────────

def test_port_busy_reports_the_listener(m):
    m.kit.busy = {8443: "nginx", 5353: ""}
    assert m.sshd.port_busy(8443) == "nginx"
    assert m.sshd.port_busy(5353) == "?", "сокет ядра: имени не видно — порт всё равно занят"
    assert m.sshd.port_busy(2223) == ""
    assert m.sshd.port_busy(22) == "sshd", "свой текущий порт — тоже занят"
    run = [e for e in m.host.events if e.kind == "run"][0]
    assert (run.argv, run.timeout) == (("ss", "-Hlntup", "sport = :8443"), S.READ_S)


@pytest.mark.parametrize("answer, name", [
    (Done(1, "", "Cannot open netlink socket\n"), "failed"),
    (ApiError("failed", {"cmd": "ss", **TIMEOUT}), "failed"),
    (ApiError("unavailable", {"cmd": "ss"}), "unavailable")])
def test_a_refusal_or_a_term_of_a_reading_program_is_a_refusal_not_an_empty_answer(m, answer, name):
    """«Не узнать» не должно дойти до вызывающего как «порт свободен» или «sshd не слушает»."""
    m.host.on(("ss",), answer)
    m.host.on(("sshd", "-T"), answer)
    for call in (lambda: m.sshd.port_busy(2222), m.sshd.listening, m.sshd.effective):
        with pytest.raises(ApiError) as ei:
            call()
        assert ei.value.name == name, ei.value


@pytest.mark.parametrize("bad", [0, 65536, -1, "22", True, 22.0, None])
def test_a_port_out_of_shape_reaches_no_program_and_starts_no_job(m, bad):
    for call in (m.sshd.port_busy, m.sshd.port_put):
        with pytest.raises(ApiError) as ei:
            call(bad)
        assert (ei.value.name, ei.value.data.get("path")) == ("invalid", "port"), ei.value
    assert m.host.events == [] and m.jobs.running() == ()


# ── порты sshd: конфиг и факт ────────────────────────────────────────────────

def test_effective_ports_come_from_the_config_dump_in_its_order(m):
    m.kit.effective = [2222, 22]
    assert m.sshd.effective() == (2222, 22)
    m.host.on(("sshd", "-T"), Done(0, "port 0\nport 70000\nport x\nportx 22\nport 22 23\nport 2200\n", ""))
    assert m.sshd.effective() == (2200,)


_SS = (f'LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid={SSHD_PID},fd=3))\n'
       f'LISTEN 0 128 [::]:2222 [::]:* users:(("sshd",pid={SSHD_PID},fd=4))\n'
       'LISTEN 0 4096 127.0.0.1:53 0.0.0.0:* users:(("dnsmasq",pid=700,fd=5))\n'
       'LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=800,fd=6))\n'
       # rpcbind.socket на OMV: держатели — rpcbind и systemd (pid 1); сервис
       # остановлен — останется один systemd
       'LISTEN 0 4096 0.0.0.0:111 0.0.0.0:* users:(("rpcbind",pid=765,fd=4),("systemd",pid=1,fd=146))\n'
       'LISTEN 0 4096 [::]:111 [::]:* users:(("systemd",pid=1,fd=148))\n'
       # чужой процесс с именем sshd под обычным пользователем
       'LISTEN 0 128 0.0.0.0:2200 0.0.0.0:* users:(("sshd",pid=9001,fd=3))\n')


def test_listening_ports_are_real_sshd_sockets_only(m):
    """Имя процесса подделывается; сокеты socket-юнитов (rpcbind :111 на OMV)
    держит systemd. Порт sshd — только у сокета настоящего sshd (бинарь + uid 0)."""
    m.host.on(("ss", "-Hltnp"), Done(0, _SS, ""))
    m.host.links["/proc/9001/exe"] = "/home/u/sshd"
    m.host.owners["/proc/9001"] = 1000
    assert m.sshd.listening() == (2222,)
    assert [e.timeout for e in m.host.events] == [S.LISTEN_S], "без socket-активации — одна программа"


def test_a_real_sshd_is_told_by_its_binary_and_its_owner(m):
    m.host.links.update({"/proc/613/exe": "/usr/sbin/sshd (deleted)", "/proc/9001/exe": "/home/u/sshd",
                         "/proc/9002/exe": "/usr/sbin/sshd", "/proc/9003/exe": "/usr/sbin/sshd-session"})
    m.host.owners.update({"/proc/613": 0, "/proc/9001": 1000, "/proc/9002": 1000, "/proc/9003": 0})
    assert m.sshd._is_sshd(SSHD_PID) and m.sshd._is_sshd(613), "бинарь обновлён под работающим демоном — он тот же"
    assert not m.sshd._is_sshd(9001), "sshd с таким именем, но не root"
    assert not m.sshd._is_sshd(9002), "sshd с таким бинарём, но не root"
    assert not m.sshd._is_sshd(9003), "другой бинарь"
    assert not m.sshd._is_sshd(4242), "процесса нет"


def test_listening_ports_are_empty_when_sshd_is_down(m):
    m.host.on(("ss", "-Hltnp"), Done(0, "\n".join(_SS.splitlines()[2:6]) + "\n", ""))
    assert m.sshd.listening() == (), "сокеты systemd без socket-активации sshd — не его порты"
    assert m.kit.runs("sshd") == []


def test_listening_ports_fall_back_to_the_config_under_socket_activation():
    m = _M(socket=True)
    m.kit.effective = [2200]
    assert m.sshd.listening() == (2200,)
    assert [c[0] for c in m.host.commands()] == ["ss", "systemctl", "sshd"]
    assert {e.timeout for e in m.host.events} == {S.LISTEN_S}


@pytest.mark.parametrize("prefix", [("systemctl", "is-enabled", "--quiet", "ssh.socket"), ("sshd", "-T")])
def test_a_program_that_fails_on_the_fallback_path_is_a_refusal_not_no_ports(prefix):
    m = _M(socket=True)
    m.host.on(prefix, ApiError("failed", {"cmd": prefix[0], **TIMEOUT}))
    with pytest.raises(ApiError):
        m.sshd.listening()


# ── владелец конфига ─────────────────────────────────────────────────────────

OMV_HEAD = ("# This file is auto-generated by openmediavault (https://www.openmediavault.org)\n"
            "# WARNING: Do not edit this file, your changes will get lost.\n\nProtocol 2\n"
            "HostKey /etc/ssh/ssh_host_rsa_key\nPort 22\n")
SSH_KEY = "conf.service.ssh"


def _owner(main, *, omv=None, omv_db=False, dropins=()):
    host = FakeHost()
    kit = SshdHost(host, main=main, omv=omv)
    if omv_db:
        host.files[S.OMV_CONFIG] = File(b"<config/>", 0o600)
    for name, text in dropins:
        kit.put(name, text)
    return Sshd(host, Jobs()), host, kit


def test_owner_is_omv_by_header_and_its_database():
    """Шапка OMV 7 — дословно с живых шлюзов; порт владельца — из его базы."""
    sshd, host, kit = _owner(OMV_HEAD, omv={SSH_KEY: {"enable": True, "port": 22}}, omv_db=True)
    o = sshd.owner()
    assert o == SshdOwner("omv", "OMV: Службы → SSH → «Порт», затем «Применить»", 22,
                          "This file is auto-generated by openmediavault (https://www.openmediavault.org)", (SSHD_MAIN,))
    assert [e.timeout for e in host.events] == [S.SLOW_S]
    # база не отвечает (программы нет, срок, отказ, не JSON), шапка есть — всё равно OMV, порт неизвестен
    for answer in (ApiError("unavailable", {"cmd": "omv-confdbadm"}), ApiError("failed", {"cmd": "omv-confdbadm", **TIMEOUT}),
                   Done(1, "", "boom"), Done(0, "не JSON", ""), Done(0, "[1, 2]", ""), Done(0, "", "")):
        host.on(("omv-confdbadm", "read"), answer)
        o = sshd.owner()
        assert (o.kind, o.port) == ("omv", None), answer
    # шапка чужая, но база OMV отвечает про sshd — владелец OMV
    sshd, host, kit = _owner("Port 22\n", omv={SSH_KEY: {"enable": True, "port": 2222}}, omv_db=True)
    assert sshd.owner().port == 2222
    kit.omv[SSH_KEY]["port"] = 70000
    assert sshd.owner() == SshdOwner("omv", S.OMV_WHERE, None, "Port 22", (SSHD_MAIN,)), "порт не по форме — не узнан"


def test_plain_debian_and_cloud_init_have_no_owner():
    sshd, host, _ = _owner("# This is the sshd server system-wide configuration file.\n"
                           "Include /etc/ssh/sshd_config.d/*.conf\n#Port 22\n",
                           dropins=[("50-cloud-init.conf", "# Managed by cloud-init\nPasswordAuthentication no\n")])
    assert sshd.owner() == SshdOwner("", "", None, "", ())
    assert host.events == [], "без базы OMV её программу не зовём"


def test_our_own_header_does_not_make_us_a_foreign_owner():
    """Своя шапка «Port managed by awg-bot» подпадает под «managed by» — но
    это владелец-бот, а не чужой генератор."""
    sshd, _, _ = _owner(OUR_HEAD + "Include /etc/ssh/sshd_config.d/*.conf\nPort 2222\n")
    assert sshd.owner().kind == ""


def test_a_generator_header_without_the_omv_database_is_a_generator():
    """Файл с шапкой «do not edit», но без базы OMV: владелец — «иная
    программа», с найденной строкой в detail."""
    sshd, host, kit = _owner("Port 22\n", dropins=[("10-ansible.conf", "# Ansible managed: do not edit\nPort 2200\n"),
                                                   (".hidden.conf", "# managed by nobody\n"),
                                                   ("notes.txt", "# do not edit\n")])
    o = sshd.owner()
    assert (o.kind, o.where, o.port, o.detail, o.files) == (
        "generator", "", None, "Ansible managed: do not edit", (f"{SSHD_DROPINS}/10-ansible.conf",))
    host.files[SSHD_MAIN] = File(OMV_HEAD.encode(), 0o644)
    o = sshd.owner()
    assert (o.kind, o.files) == ("generator", (SSHD_MAIN,))


def test_an_unreadable_or_missing_config_is_read_as_no_header():
    sshd, host, _ = _owner(None)
    assert sshd.owner().kind == ""
    host.files[SSHD_MAIN] = File(b"# do not edit\n" + b"x" * (1 << 20), 0o644)
    assert sshd.owner().kind == "", "файл длиннее предела чтения — шапки не видно, как у нечитаемого"


def test_omv_firewall_rules_are_counted_and_no_answer_is_zero():
    sshd, host, kit = _owner("Port 22\n", omv={"conf.system.network.iptables.rule": [{"a": 1}, {"a": 2}]})
    assert sshd.omv_firewall_rules() == 2
    assert host.commands() == [("omv-confdbadm", "read", "conf.system.network.iptables.rule")]
    for answer in (Done(0, "", ""), Done(0, "{}", ""), Done(0, "не JSON", ""), Done(1, "", "boom"),
                   ApiError("unavailable", {"cmd": "omv-confdbadm"}), ApiError("failed", {"cmd": "omv-confdbadm", **TIMEOUT})):
        host.on(("omv-confdbadm", "read"), answer)
        assert sshd.omv_firewall_rules() == 0, answer


# ── смена порта ──────────────────────────────────────────────────────────────

def test_port_put_rewrites_configs_and_restarts_the_service(m):
    m.host.files[SSHD_MAIN].mode = 0o600
    got = m.sshd.move(2222)
    assert (got.ok, got.how) == (True, "")
    assert got.out.splitlines() == [f"{SSHD_MAIN}: Port 2222", f"{CLOUD}: Port 2222", "sshd слушает 2222"]
    assert m.kit.text() == OUR_HEAD + "Include /etc/ssh/sshd_config.d/*.conf\nPort 2222\n"
    assert m.kit.text(CLOUD).startswith("# Port 22") and "PasswordAuthentication no" in m.kit.text(CLOUD)
    assert (m.host.files[SSHD_MAIN].mode, m.host.files[CLOUD].mode) == (0o600, 0o644), "права прежнего файла"
    assert SSHD_SOCKET_DROPIN not in m.host.files, "без socket-активации drop-in к ssh.socket не нужен"
    cmds = m.host.commands()
    assert m.restarts() == [("systemctl", "restart", "ssh.service")]
    assert cmds.index(("sshd", "-t")) < cmds.index(("sshd", "-T")) < cmds.index(("systemctl", "restart", "ssh.service")), \
        "проверка ДО рестарта"
    assert m.host.kinds()[:2] == ["write", "write"], "сначала файлы, потом программы"
    terms = {e.argv[:2]: e.timeout for e in m.host.events if e.kind == "run"}
    assert terms[("sshd", "-t")] == terms[("sshd", "-T")] == terms[("systemctl", "is-enabled")] == 20.0
    assert terms[("systemctl", "restart")] == 60.0
    assert m.kit.listening == [2222] and m.clock.slept == 0


def test_the_service_unit_is_the_one_the_host_has(m):
    m.kit.units = {"sshd.service"}
    assert m.sshd.move(2222).ok and m.restarts() == [("systemctl", "restart", "sshd.service")]
    m.kit.units = set()
    assert m.sshd.move(2200).ok and m.restarts()[-1] == ("systemctl", "restart", "ssh.service")


def test_a_config_already_on_the_port_is_not_rewritten(m):
    assert m.sshd.move(2222).ok
    before, writes = m.snap(), m.host.kinds().count("write")
    got = m.sshd.move(2222)
    assert got.ok and got.out == "sshd слушает 2222"
    assert m.snap() == before and m.host.kinds().count("write") == writes


def test_socket_activated_host_gets_a_socket_dropin():
    m = _M(socket=True)
    got = m.sshd.move(2222)
    assert got.ok and "ssh.socket: ListenStream=2222" in got.out.splitlines()
    assert m.host.files[SSHD_SOCKET_DROPIN] == File(b"[Socket]\nListenStream=\nListenStream=2222\n", 0o644)
    mk = [e for e in m.host.events if e.kind == "mkdir"]
    assert [(e.path, e.mode) for e in mk] == [("/etc/systemd/system/ssh.socket.d", 0o755)]
    cmds = m.host.commands()
    assert cmds.index(("systemctl", "daemon-reload")) < cmds.index(("systemctl", "stop", "ssh.service")) \
        < cmds.index(("systemctl", "restart", "ssh.socket")), "иначе прежний sshd держит прежний порт"
    assert m.kit.listening == [2222]
    m.host.on(("systemctl", "stop"), Done(5, "", "Unit ssh.service not loaded.\n"))
    assert m.sshd.move(2200).ok, "остановка службы, которой нет, — не провал"


def test_refused_config_restores_files_and_does_not_restart(m):
    before = m.snap()
    m.kit.check_ok = False
    got = m.sshd.move(2222)
    assert (got.ok, got.how, got.out) == (False, "check", "sshd -t: Bad configuration option")
    assert m.snap() == before and m.restarts() == []


def test_unexpected_effective_ports_restore_files(m):
    """`sshd -T` — истина: если после правки он называет не только наш порт
    (например, ListenAddress с портом в месте, которого мы не знаем), —
    не рестартуем и возвращаем файлы."""
    before = m.snap()
    m.kit.effective = [2222, 22]
    got = m.sshd.move(2222)
    assert (got.ok, got.how) == (False, "effective")
    assert got.out == ("sshd применил бы порты 2222, 22, а не 2222 — в конфиге есть что-то, чего я не понял; "
                       "поправь руками")
    assert m.snap() == before and m.restarts() == []
    m.kit.effective = [22]
    assert m.sshd.move(2222).out.startswith("sshd применил бы порт 22, а не 2222 — ")
    m.host.on(("sshd", "-T"), Done(0, "permitrootlogin no\n", ""))
    assert m.sshd.move(2222).out.startswith("sshd применил бы порт по умолчанию, а не 2222 — ")
    m.host.on(("sshd", "-T"), Done(255, "", ""))
    assert m.sshd.move(2222).out == "sshd -T: код 255"
    assert m.snap() == before and m.restarts() == []


def test_listen_address_with_port_is_refused_before_writing(m):
    m.host.files[SSHD_MAIN] = File(b"ListenAddress 0.0.0.0:22\n", 0o644)
    before = m.snap()
    got = m.sshd.move(2222)
    assert (got.ok, got.how, got.out) == (False, "listen", f"в {SSHD_MAIN} порт задан через ListenAddress — поправь руками")
    assert m.snap() == before and m.host.events == []


@pytest.mark.parametrize("line", ["ListenAddress 0.0.0.0:22", "ListenAddress [::]:22",
                                  "ListenAddress host.example:2200 rdomain vrf1"])
def test_listen_address_with_port_in_a_dropin_leaves_every_file_as_it_was(m, line):
    """ListenAddress с портом нашёлся в drop-in'е, а главный файл к тому
    моменту уже был переписан — и отказ оставлял его таким без отката."""
    m.kit.put("50-listen.conf", line + "\n")
    before = m.snap()
    got = m.sshd.move(2222)
    assert not got.ok and got.out == f"в {SSHD_DROPINS}/50-listen.conf порт задан через ListenAddress — поправь руками"
    assert m.snap() == before
    assert m.host.events == [], "до проверки всех файлов — ни одной команды и ни одной записи"


@pytest.mark.parametrize("line", ["ListenAddress 2001:db8::1", "ListenAddress ::", "ListenAddress 0.0.0.0"])
def test_listen_address_without_a_port_is_not_mistaken_for_one(m, line):
    """IPv6 без скобок порта не несёт: `2001:db8::1` прежний шаблон `.*:\\d+`
    принимал за «адрес:порт» и отказывал в смене порта."""
    m.kit.put("50-listen.conf", line + "\n")
    assert m.sshd.move(2222).ok and "Port 2222" in m.kit.text()


def test_a_missing_main_config_is_created_and_taken_away_on_a_rollback(m):
    del m.host.files[SSHD_MAIN]
    before = m.snap()
    assert m.sshd.move(2222).ok and m.kit.text() == OUR_HEAD + "Port 2222\n"
    assert m.host.files[SSHD_MAIN].mode == 0o644
    del m.host.files[SSHD_MAIN]
    m.kit.put("10-cloud.conf", "Port 22\nPasswordAuthentication no\n")
    m.kit.check_ok = False
    assert not m.sshd.move(2200).ok
    assert m.snap() == before, "файла не было — после отката его снова нет"


def test_bytes_that_are_not_utf8_survive_the_rewrite(m):
    m.host.files[SSHD_MAIN] = File(b"# \xff\xfe comment\nPort 22\n", 0o644)
    assert m.sshd.move(2222).ok
    assert m.host.files[SSHD_MAIN].data == OUR_HEAD.encode() + b"# \xff\xfe comment\nPort 2222\n"


# ── откат во всех точках провала ─────────────────────────────────────────────

def _fail(prefix, answer):
    return lambda m: m.host.on(prefix, answer)


GONE = lambda cmd: ApiError("unavailable", {"cmd": cmd})          # noqa: E731
LATE = lambda cmd: ApiError("failed", {"cmd": cmd, **TIMEOUT})    # noqa: E731
SPAWN = ApiError("failed", {"cmd": "sshd", "why": "spawn", "os": "ENOMEM"})
ENOSPC = "[Errno 28] No space left on device"

# (имя, сокет, как сломать, слово итога, причина, перезапусков всего, перечиток юнитов всего)
POINTS = [
    ("запись главного файла", False, lambda m: m.fail_write(SSHD_MAIN), "write",
     f"{SSHD_MAIN}: {ENOSPC}: '{SSHD_MAIN}'", 0, 0),
    ("запись второго файла", False, lambda m: m.fail_write(CLOUD), "write", f"{CLOUD}: {ENOSPC}: '{CLOUD}'", 0, 0),
    ("sshd нет на хосте", False, _fail(("sshd", "-t"), GONE("sshd")), "program", "sshd: программы нет на хосте", 0, 0),
    ("sshd -t не запустился", False, _fail(("sshd", "-t"), SPAWN), "program", "sshd: не запустилась (ENOMEM)", 0, 0),
    ("sshd -t не ответил", False, _fail(("sshd", "-t"), LATE("sshd")), "timeout", "sshd: не ответила за 20 с", 0, 0),
    ("sshd -T не ответил", False, _fail(("sshd", "-T"), LATE("sshd")), "timeout", "sshd: не ответила за 20 с", 0, 0),
    ("systemctl нет", False, _fail(("systemctl", "is-enabled", "--quiet", "ssh.socket"), GONE("systemctl")), "program",
     "systemctl: программы нет на хосте", 0, 0),
    ("запись drop-in сокета", True, lambda m: m.fail_write(SSHD_SOCKET_DROPIN), "write",
     f"{SSHD_SOCKET_DROPIN}: {ENOSPC}: '{SSHD_SOCKET_DROPIN}'", 0, 1),
    ("перечитка юнитов не ответила", True, _fail(("systemctl", "daemon-reload"), LATE("systemctl")), "timeout",
     "systemctl: не ответила за 20 с", 0, 2),
    ("остановка службы не ответила", True, _fail(("systemctl", "stop"), LATE("systemctl")), "timeout",
     "systemctl: не ответила за 60 с", 0, 2),
    ("список юнитов не ответил", False, _fail(("systemctl", "list-unit-files", "--no-legend"), LATE("systemctl")),
     "timeout", "systemctl: не ответила за 20 с", 0, 0),
    ("перезапуск отказал", False, lambda m: setattr(m.kit, "fail_restart", 1), "restart",
     "systemctl restart ssh.service: Job for ssh.service failed.", 2, 0),
    ("перезапуск сокета отказал", True, lambda m: setattr(m.kit, "fail_restart", 1), "restart",
     "systemctl restart ssh.socket: Job for ssh.socket failed.", 2, 2),
    ("никто не слушает", False, lambda m: setattr(m.kit, "silent", True), "silent",
     "после перезапуска порт 2222 никто не слушает — вернул как было", 2, 0),
    ("никто не слушает, сокет", True, lambda m: setattr(m.kit, "silent", True), "silent",
     "после перезапуска порт 2222 никто не слушает — вернул как было", 2, 2),
    ("проба слушателя не ответила", False, _fail(("ss", "-Hltn"), LATE("ss")), "timeout", "ss: не ответила за 20 с", 2, 0),
]


@pytest.mark.parametrize("name, socket, breaker, how, text, restarts, reloads", POINTS, ids=[p[0] for p in POINTS])
def test_any_failure_leaves_every_file_as_it_was(name, socket, breaker, how, text, restarts, reloads):
    m = _M(socket=socket)
    if socket:
        m.host.files[SSHD_SOCKET_DROPIN] = File(b"[Socket]\nListenStream=\nListenStream=2200\n", 0o600)
    before = m.snap()
    breaker(m)
    got = m.sshd.move(2222)
    assert (got.ok, got.how, got.out) == (False, how, text)
    assert how in PORT_PUT_HOWS
    assert m.snap() == before, "файлы и права — как были"
    assert len(m.restarts()) == restarts, m.restarts()
    assert len(m.kit.runs("systemctl", "daemon-reload")) == reloads


def test_a_failed_restart_is_repeated_with_the_old_files_and_only_then_reported(m):
    m.kit.fail_restart = 1
    assert not m.sshd.move(2222).ok
    assert m.kit.listening == [22], "второй перезапуск — уже с прежним конфигом"
    back = [e for e in m.host.events if e.kind in ("write", "remove") or e.argv[:2] == ("systemctl", "restart")][-3:]
    assert [e.kind for e in back] == ["write", "write", "run"], "сначала файлы назад, потом перезапуск"


def test_nobody_listening_after_restart_rolls_back_and_restarts_again(m):
    m.kit.silent = True
    assert not m.sshd.move(2222).ok
    assert m.clock.slept >= 5.0, "откат — только после полного срока ожидания слушателя"
    probes = len(m.kit.runs("ss"))
    assert 2 <= probes <= 20, f"слушатель опрашивается с паузами, а не холостым циклом: {probes} проб"


def test_a_listener_that_comes_up_late_is_waited_for(m):
    real, seen = m.kit._ss, []

    def slow(argv, stdin):
        seen.append(argv)
        return Done(0, "", "") if len(seen) < 4 else real(argv, stdin)
    m.host.on(("ss", "-Hltn"), slow)
    assert m.sshd.move(2222).ok and len(seen) == 4 and m.clock.slept == 1.5


def test_a_socket_dropin_that_was_not_there_is_removed_on_a_rollback():
    m = _M(socket=True)
    before = m.snap()
    m.kit.silent = True
    assert not m.sshd.move(2222).ok
    assert m.snap() == before and SSHD_SOCKET_DROPIN not in m.host.files
    cmds = m.host.commands()
    last_reload = len(cmds) - 1 - cmds[::-1].index(("systemctl", "daemon-reload"))
    assert cmds[last_reload + 1:] == [("systemctl", "stop", "ssh.service"), ("systemctl", "restart", "ssh.socket")], \
        "откат: юниты перечитаны без drop-in'а, потом те же команды"


def test_an_unexpected_failure_after_writing_restores_the_files_and_ends_the_job_as_failed(m):
    before = m.snap()
    m.host.on(("sshd", "-T"), RuntimeError("sshd пропал"))
    job = m.jobs.wait(m.sshd.port_put(2222).job, 5)
    assert (job.done, job.ok, job.how, job.kind) == (True, False, "error", "sshdport") and job.how not in PORT_PUT_HOWS
    assert m.snap() == before and m.restarts() == []


def test_a_rollback_that_cannot_run_its_commands_still_reports_the_first_reason(m):
    m.kit.silent = True
    real = m.kit._restart

    def restart(argv, stdin):
        if len(m.restarts()) > 1:                        # перезапуск отката
            raise LATE("systemctl")
        return real(argv, stdin)
    m.host.on(("systemctl", "restart"), restart)
    before = m.snap()
    got = m.sshd.move(2222)
    assert (got.how, got.out) == ("silent", "после перезапуска порт 2222 никто не слушает — вернул как было")
    assert m.snap() == before


def test_a_file_that_cannot_be_put_back_does_not_stop_the_rest_of_the_rollback(m):
    m.kit.check_ok = False
    before = m.snap()
    real, calls = m.host.write, []

    def write(p, data, *, mode=0o600):
        calls.append(p)
        if p == SSHD_MAIN and calls.count(SSHD_MAIN) == 2:
            raise OSError(errno.EIO, "Input/output error", p)
        real(p, data, mode=mode)
    m.host.write = write
    got = m.sshd.move(2222)
    assert (got.ok, got.how) == (False, "check")
    assert m.host.files[CLOUD] == File(*before[CLOUD]), "второй файл возвращён, хотя первый не записался"


# ── задание ──────────────────────────────────────────────────────────────────

def test_port_put_is_a_job_and_a_second_one_is_busy_while_readings_go_alongside(m):
    go = threading.Event()
    real = m.kit._check
    m.host.on(("sshd", "-t"), lambda argv, stdin: (go.wait(5), real(argv, stdin))[1])
    started = m.sshd.port_put(2222)
    try:
        with pytest.raises(ApiError) as ei:
            m.sshd.port_put(2200)
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "job", "kind": "sshdport"}), ei.value
        assert m.sshd.port_busy(8443) == "" and m.sshd.owner().kind == ""
    finally:
        go.set()
    job = m.jobs.wait(started.job, 5)
    assert (job.kind, job.done, job.ok) == ("sshdport", True, True) and job.out.endswith("sshd слушает 2222")
    assert m.jobs.wait(m.sshd.port_put(2200).job, 5).ok, "первое кончилось — следующее идёт"


# ── провод ───────────────────────────────────────────────────────────────────

def _link(tmp_path, host, client="agent"):
    built = core_over(host, str(tmp_path / "desired"))
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return ip


@pytest.mark.parametrize("client", ["agent", "open", "cli", "guest"])
def test_only_the_agent_class_sees_the_host_operations(tmp_path, client):
    ip = _link(tmp_path, FakeHost(), client)
    seen = set()
    for op in sorted(ops_of(host_api.Api, "host")):
        try:
            ip.call(f"host.{op}", {})
            seen.add(op)
        except RemoteError as e:
            if e.name != "unknown_op":
                seen.add(op)
    assert seen == (set(ops_of(host_api.Api, "host")) if client == "agent" else set()), seen


def test_the_operations_answer_over_the_wire_and_the_job_is_waited_through_the_job_module(tmp_path, monkeypatch):
    host = FakeHost()
    kit = SshdHost(host, omv={SSH_KEY: {"port": 22}, "conf.system.network.iptables.rule": [1]})
    host.files[S.OMV_CONFIG] = File(b"<config/>", 0o600)
    kit.busy = {8443: "nginx"}
    ip = _link(tmp_path, host)
    api = remote(host_api.Api, "host", ip)
    assert api.port_busy(8443) == "nginx" and api.sshd_effective() == (22,) and api.sshd_listening() == (22,)
    assert api.sshd_owner() == SshdOwner("omv", S.OMV_WHERE, 22, "Include /etc/ssh/sshd_config.d/*.conf", (SSHD_MAIN,))
    assert api.omv_firewall_rules() == 1
    for bad in (0, 65536):
        with pytest.raises(ValueError):
            api.port_busy(bad)
        with pytest.raises(ValueError):
            api.sshd_port_put(bad)
    job = remote(job_api.Api, "job", ip).wait(api.sshd_port_put(2222).job, 5)
    assert (job.kind, job.ok, job.out.splitlines()[-1]) == ("sshdport", True, "sshd слушает 2222")
    host.on(("ss",), Done(1, "", "Cannot open netlink socket\n"))
    with pytest.raises(RemoteError) as ei:
        api.sshd_listening()
    assert (ei.value.name, ei.value.data.get("cmd")) == ("failed", "ss"), ei.value
