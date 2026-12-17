"""Подставная система обвязки службы хоста: программы на диске корня, их ответы и журнал,
файлы корня, окружение сборки.

Цена ошибки: подставная программа, которая отвечает не тем, что задал тест, или журнал,
который теряет запуск, превращают тесты службы хоста в зелёные при сломанном теле — «отказ
программы» проверяется ответом кода 0, «программа не запускалась» — пустым журналом, который
просто не записали. Программа, которая не умеет «не отвечать», делает непроверяемым правило
«срок вышел — отказ по сроку, а не зависание».
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
from pathlib import Path

import pytest

from tests5.kit.core import models
from tests5.kit.core.system import PROGRAM_DIRS, SCRIPTS, FakeSystem, alive, answer

CLEAN_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"}


def _run(system: FakeSystem, name: str, *args: str, stdin: bytes | None = None,
         env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:
    """Запуск так, как запускает служба хоста: полный путь, чистое окружение, вход или /dev/null."""
    return subprocess.run([str(system.path(f"/usr/bin/{name}")), *args], input=stdin,
                          stdin=None if stdin is not None else subprocess.DEVNULL,
                          env=env or CLEAN_ENV, capture_output=True, timeout=30, close_fds=True)


def test_a_program_answers_exactly_the_output_and_code_the_test_named(core_system):
    """Ответ программы — ровно заданный: вывод, поток ошибок, код."""
    core_system.program("ss", out="LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n", err="note\n", code=3)
    done = _run(core_system, "ss", "-Hltnp")
    assert (done.returncode, done.stdout, done.stderr) == (3, b"LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n", b"note\n")


def test_the_journal_keeps_argv_stdin_and_the_given_environment(core_system):
    """Журнал называет argv, вход и окружение запуска — как их дал запускающий, без добавок
    интерпретатора самой подставной программы."""
    core_system.install("nft")
    _run(core_system, "nft", "-f", "-", stdin=b"table inet t {}\n", env={**CLEAN_ENV, "WG_HIDE_KEYS": "never"})
    [call] = core_system.calls("nft")
    assert call.argv == ("nft", "-f", "-"), call
    assert call.stdin == b"table inet t {}\n", call
    assert call.env == {**CLEAN_ENV, "WG_HIDE_KEYS": "never"}, call.env
    assert call.fds == (), f"дескрипторы запускающего не дошли бы до программы при close_fds: {call.fds}"


def test_without_stdin_the_program_reads_nothing(core_system):
    core_system.install("cat")
    _run(core_system, "cat")
    assert core_system.calls("cat")[0].stdin == b""


def test_the_most_detailed_rule_wins_and_among_equal_the_later(core_system):
    """`args` и `has` вместе — подробность; из равных — заведённое позже."""
    core_system.program("systemctl", out="any\n")
    core_system.program("systemctl", out="restart\n", args=["restart"])
    core_system.program("systemctl", out="restart-agent\n", args=["restart"], has=["awg-agent.service"])
    core_system.program("systemctl", out="restart-later\n", args=["restart"])
    assert _run(core_system, "systemctl", "restart", "awg-agent.service").stdout == b"restart-agent\n"
    assert _run(core_system, "systemctl", "restart", "awg-bot.service").stdout == b"restart-later\n"
    assert _run(core_system, "systemctl", "show").stdout == b"any\n"


def test_answers_go_in_turn_and_the_last_one_repeats(core_system):
    core_system.answers("modinfo", answer("one\n"), answer("two\n", code=1))
    got = [_run(core_system, "modinfo").stdout for _ in range(3)]
    codes = [c["code"] for c in core_system.finished("modinfo")]
    assert got == [b"one\n", b"two\n", b"two\n"] and codes == [0, 1, 1], (got, codes)


def test_an_unscripted_call_answers_zero_without_output_and_is_marked_so(core_system):
    core_system.install("ip")
    done = _run(core_system, "ip", "link")
    assert (done.returncode, done.stdout) == (0, b"")
    assert core_system.calls("ip")[0].rule is None, "вызов без правила обязан быть виден как таковой"


def test_a_program_lies_in_every_program_directory_and_uninstall_takes_it_from_all(core_system):
    core_system.install("smartctl")
    assert all(core_system.path(f"/{d}/smartctl").is_file() for d in PROGRAM_DIRS)
    core_system.uninstall("smartctl")
    assert not any(core_system.exists(f"/{d}/smartctl") for d in PROGRAM_DIRS)


def test_a_program_is_a_link_to_the_shared_launcher_and_answers_by_the_rules_of_its_name(core_system):
    """Исполняемая программа — ссылка на общий запускатель: новый исполняемый файл система
    проверяет в первый запуск сама, и короткий срок службы хоста не ждал бы этой проверки."""
    from tests5.kit.core.system import launcher
    core_system.program("smartctl", out="ok\n")
    assert os.readlink(core_system.path("/usr/sbin/smartctl")) == str(launcher())
    assert _run(core_system, "smartctl", "-a").stdout == b"ok\n"
    real = core_system.program_at("/opt/helper-DUMMY", "awg-bot")
    core_system.program("awg-bot", out="installer\n", install=False)
    done = subprocess.run([str(real), "update"], env=CLEAN_ENV, capture_output=True, stdin=subprocess.DEVNULL)
    assert done.stdout == b"installer\n", done
    assert [c.args for c in core_system.calls("awg-bot")] == [("update",)], "имя правил — по пути программы"


def test_two_systems_keep_their_programs_apart(tmp_path):
    """Запускатель общий, а журнал и правила — у системы, в чьём корне лежит ссылка."""
    one, two = FakeSystem(tmp_path / "one"), FakeSystem(tmp_path / "two")
    one.program("ss", out="one\n")
    two.program("ss", out="two\n")
    assert (_run(one, "ss").stdout, _run(two, "ss").stdout) == (b"one\n", b"two\n")
    assert len(one.calls("ss")) == 1 and len(two.calls("ss")) == 1


def test_an_unstartable_program_exists_but_exec_refuses_it(core_system):
    core_system.unstartable("vcgencmd")
    assert core_system.exists("/usr/bin/vcgencmd")
    with pytest.raises(PermissionError):
        _run(core_system, "vcgencmd")
    assert core_system.calls("vcgencmd") == [], "незапустившаяся программа не пишет журнал"


def test_a_gated_program_is_seen_running_before_it_answers_and_answers_after_the_gate(core_system):
    """Ворота — событие: тест видит запуск по журналу и отпускает программу сам."""
    core_system.program("sshd", out="port 22\n", gate="g1")
    proc = subprocess.Popen([str(core_system.path("/usr/sbin/sshd")), "-T"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, env=CLEAN_ENV)
    try:
        core_system.wait_started("sshd")
        assert core_system.finished("sshd") == [], "программа ответила, не дождавшись ворот"
        core_system.open_gate("g1")
        out, _ = proc.communicate(timeout=30)
    finally:
        proc.kill()
        proc.wait()
    assert out == b"port 22\n" and len(core_system.finished("sshd")) == 1


def test_a_hanging_program_never_answers_and_dies_by_term_without_an_end_line(core_system):
    core_system.program("ss", hang=True)
    proc = subprocess.Popen([str(core_system.path("/usr/bin/ss"))], stdin=subprocess.DEVNULL, env=CLEAN_ENV)
    [call] = core_system.wait_started("ss")
    assert alive(call.pid)
    proc.terminate()
    proc.wait(timeout=30)
    assert not alive(call.pid) and core_system.finished("ss") == []


def test_a_program_that_ignores_term_survives_it_and_dies_by_kill(core_system):
    core_system.program("ss", hang=True, ignore_term=True)
    proc = subprocess.Popen([str(core_system.path("/usr/bin/ss"))], stdin=subprocess.DEVNULL, env=CLEAN_ENV)
    [call] = core_system.wait_started("ss")
    os.kill(call.pid, signal.SIGTERM)
    with pytest.raises(subprocess.TimeoutExpired):
        proc.wait(timeout=0.5)
    proc.kill()
    proc.wait(timeout=30)
    assert not alive(call.pid)


def test_wait_started_fails_the_test_instead_of_waiting_forever(core_system):
    with pytest.raises(AssertionError, match="не запустилась"):
        core_system.wait_started("ss", within=0.05)


def test_a_delivery_script_lies_in_the_scripts_directory_and_answers_by_its_name(core_system):
    real = core_system.script("awg-kernel-install.sh")
    core_system.program("awg-kernel-install.sh", out="prune: pruned\n", install=False)
    assert real == core_system.path(f"{SCRIPTS}/awg-kernel-install.sh") and os.access(real, os.X_OK)
    done = subprocess.run([str(real), "prune"], env=CLEAN_ENV, capture_output=True, stdin=subprocess.DEVNULL)
    assert done.stdout == b"prune: pruned\n" and core_system.calls("awg-kernel-install.sh")[0].args == ("prune",)


def test_the_ss_model_filters_by_kind_and_port_and_prints_the_kind_column_only_for_both():
    table = [models.sock(22), models.sock(5353, "avahi-daemon", pid=5, proto="udp"), models.sock(8080, None)]
    tcp, _, _ = models.ss(["-Hltnp"], b"", table)
    assert tcp == ('LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=812,fd=3))\n'
                   "LISTEN 0 128 0.0.0.0:8080 0.0.0.0:*\n"), tcp
    one, _, _ = models.ss(["-Hlnptu", "sport = :5353"], b"", table)
    assert one == 'udp UNCONN 0 128 0.0.0.0:5353 0.0.0.0:* users:(("avahi-daemon",pid=5,fd=3))\n', one
    assert models.ss(["-Hlnptu", "sport", "=", ":9"], b"", table)[0] == ""


def test_a_handler_answers_inside_the_program_process(core_system):
    models.listening(core_system, [models.sock(2222)])
    assert b"0.0.0.0:2222" in _run(core_system, "ss", "-Hltnp").stdout


# ── файлы корня ──────────────────────────────────────────────────────────────
def test_files_live_under_the_root_by_their_host_paths(core_system):
    real = core_system.file("/proc/uptime", "4242.17 100.00\n", 0o444)
    assert real == core_system.root / "proc/uptime" and real.read_text() == "4242.17 100.00\n"
    assert core_system.mode("/proc/uptime") == 0o444
    assert core_system.logical(real) == "/proc/uptime" and core_system.logical("/etc/x") == "/etc/x"
    with pytest.raises(ValueError):
        core_system.path("proc/uptime")


def test_a_link_keeps_its_text_and_tree_lists_files_by_host_paths(core_system):
    core_system.link("/proc/812/exe", "/usr/sbin/sshd")
    assert os.readlink(core_system.path("/proc/812/exe")) == "/usr/sbin/sshd"
    core_system.file("/etc/ssh/sshd_config", "Port 22\n")
    assert core_system.tree("/etc/ssh") == {"/etc/ssh/sshd_config": b"Port 22\n"}


def _touched(monkeypatch) -> list[str]:
    """Пути, которые удалялись или меняли права на месте (`os.unlink`, `os.remove`, `shutil.rmtree`,
    `os.chmod`)."""
    gone: list[str] = []
    for owner, name in ((os, "unlink"), (os, "remove"), (shutil, "rmtree"), (os, "chmod")):
        real = getattr(owner, name)

        def spy(path, *args, _real=real, **kwargs):
            gone.append(os.fspath(path))
            return _real(path, *args, **kwargs)
        monkeypatch.setattr(owner, name, spy)
    return gone


def test_a_file_over_an_existing_one_replaces_it_and_never_removes_it(core_system, monkeypatch):
    """Служба хоста, читающая путь в этот миг, видит прежний файл или новый с нужными правами —
    не «файла нет»: «файла нет» тест делает явно, `remove()`."""
    real = core_system.file("/etc/amnezia/amneziawg/awg0.conf", "old\n", 0o644)
    gone = _touched(monkeypatch)
    core_system.file("/etc/amnezia/amneziawg/awg0.conf", "new\n", 0o600)
    core_system.link("/proc/812/exe", "/usr/sbin/sshd")
    core_system.link("/proc/812/exe", "/usr/bin/other")
    assert str(real) not in gone and str(core_system.path("/proc/812/exe")) not in gone, gone
    assert real.read_text() == "new\n" and core_system.mode("/etc/amnezia/amneziawg/awg0.conf") == 0o600
    assert os.readlink(core_system.path("/proc/812/exe")) == "/usr/bin/other"
    assert sorted(core_system.path("/etc/amnezia/amneziawg").iterdir()) == [real], "временный файл остался рядом"


def test_an_unreadable_file_exists_and_does_not_read(core_system):
    real = core_system.unreadable("/etc/awg-bot/awg.state")
    assert core_system.exists("/etc/awg-bot/awg.state")
    with pytest.raises(OSError):
        Path(real).read_bytes()


def test_remove_takes_files_links_and_directories(core_system):
    core_system.file("/a/b/c", "x")
    core_system.link("/a/l", "/nowhere")
    core_system.remove("/a/l")
    core_system.remove("/a/b")
    assert not core_system.exists("/a/l") and not core_system.exists("/a/b")


def test_the_process_model_names_binary_and_uid(core_system):
    """Картина «настоящий sshd»: ссылка на бинарь и `Uid:` 0 в `status` — то, по чему
    служба хоста отличает его от процесса, назвавшегося sshd."""
    models.real_sshd(core_system)
    models.process(core_system, 900, exe="/tmp/sshd", uid=1000)
    assert os.readlink(core_system.path("/proc/812/exe")) == "/usr/sbin/sshd"
    assert "Uid:\t0\t0\t0\t0" in core_system.read("/proc/812/status").decode()
    assert "Uid:\t1000\t" in core_system.read("/proc/900/status").decode()


def test_the_environment_names_the_root_and_logical_paths_and_leaves_path_alone(core_system):
    """Корень — одной переменной; пути службы хоста — логические (внутри корня); `PATH`
    процесса не трогается: программы служба хоста ищет в каталогах корня, а не по `PATH`."""
    env = core_system.env()
    assert env["AWG_CORE_ROOT"] == str(core_system.root)
    assert env["AWG_CORE_ROLE"] == "server" and core_system.env(role="gateway")["AWG_CORE_ROLE"] == "gateway"
    logical = {k: v for k, v in env.items()
               if k not in ("AWG_CORE_ROOT", "AWG_CORE_ROLE", "AWG_CORE_SOCK", "AWG_CORE_AGENT_UID")}
    assert all(v.startswith("/") and not v.startswith(str(core_system.base)) for v in logical.values()), logical
    assert "PATH" not in env and env["AWG_CORE_AGENT_UID"] == str(os.getuid())
    assert core_system.path(env["AWG_CORE_SCRIPTS"].rstrip("/")).is_dir()


def test_the_environment_fixture_puts_it_into_the_process(core_env):
    assert all(os.environ[k] == v for k, v in core_env.items())


# ── картина sshd ─────────────────────────────────────────────────────────────
def test_the_sshd_world_answers_ss_sshd_and_systemctl_from_one_picture(core_system):
    """`sshd -T` — порты конфигов; `systemctl restart` — слушать прочитанное; `ss` — что слушает."""
    world = models.SshdWorld(core_system)
    world.put("10-cloud.conf", "Port 2222\n")
    assert b"port 22\nport 2222\n" in _run(core_system, "sshd", "-T").stdout
    assert b"0.0.0.0:22 " in _run(core_system, "ss", "-Hltnp").stdout
    _run(core_system, "systemctl", "restart", "ssh.service")
    out = _run(core_system, "ss", "-Hltnp").stdout
    assert b"0.0.0.0:2222 " in out and world.get()["restarts"] == ["ssh.service"], out


def test_the_sshd_world_refuses_checks_and_restarts_when_told(core_system):
    world = models.SshdWorld(core_system, check_ok=False)
    assert _run(core_system, "sshd", "-t").returncode != 0
    world.set(fail_restart=1)
    assert _run(core_system, "systemctl", "restart", "ssh.service").returncode == 1
    assert _run(core_system, "systemctl", "restart", "ssh.service").returncode == 0
    world.set(silent=True)
    _run(core_system, "systemctl", "restart", "ssh.service")
    assert _run(core_system, "ss", "-Hltnp").stdout == b""


def test_the_sshd_world_under_socket_activation_listens_by_systemd(core_system):
    models.SshdWorld(core_system, socket=True)
    assert _run(core_system, "systemctl", "is-enabled", "ssh.socket").returncode == 0
    assert b'"systemd",pid=1' in _run(core_system, "ss", "-Hltnp").stdout
    core_system.file(f"{models.SSHD_SOCKET_DROPIN}/port.conf", "[Socket]\nListenStream=\nListenStream=2222\n")
    _run(core_system, "systemctl", "restart", "ssh.socket")
    out = _run(core_system, "ss", "-Hltnp").stdout
    assert b"[::]:2222 " in out and b"0.0.0.0:2222 " not in out, "голый порт у сокета ipv6-only — только IPv6"
    core_system.file(f"{models.SSHD_SOCKET_DROPIN}/port.conf",
                     "[Socket]\nListenStream=\nListenStream=0.0.0.0:2222\nListenStream=[::]:2222\n")
    _run(core_system, "systemctl", "restart", "ssh.socket")
    out = _run(core_system, "ss", "-Hltnp").stdout
    assert b"0.0.0.0:2222 " in out and b"[::]:2222 " in out, out
    listen = _run(core_system, "systemctl", "show", "-p", "Listen", "ssh.socket").stdout
    assert listen == b"Listen=0.0.0.0:2222 (Stream)\nListen=[::]:2222 (Stream)\n", listen


def test_the_sshd_world_shows_busy_ports_of_other_processes(core_system):
    world = models.SshdWorld(core_system)
    world.set(busy={"8080": "nginx", "9090": ""})
    out = _run(core_system, "ss", "-Hltunp", "sport = :8080").stdout
    assert b'"nginx"' in out and b":9090" not in out, out
