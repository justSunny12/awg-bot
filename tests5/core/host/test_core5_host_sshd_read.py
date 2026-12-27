"""`host`: чтения о sshd по факту — кто держит порт, что sshd слушает, что применит, чей конфиг.

Порт sshd — три различимых исхода: порты узнаны (непустой ответ), sshd не запущен (пустой
ответ: программы ответили, слушателя нет), узнать не удалось (отказ с кодом и программой:
`unavailable{program}`, `failed{spawn | timeout | exit}`).

Цена ошибки: отказ или срок программы, принятый за пустой ответ, — «sshd ничего не слушает»,
и фильтр уходит с порта, на который приходит вход (человек теряет SSH-доступ); сокет чужого
процесса с именем sshd, принятый за sshd, — фильтр открыт не там; занятый порт, принятый за
свободный, — sshd переводят на порт, который держит другой процесс.
"""
from __future__ import annotations

import pytest

from awgbot.core.host.sshd import LISTEN_S
from tests5.kit.core import models, outcome
from tests5.kit.core.models import SshdWorld
from tests5.kit.core.system import alive


# ── port_busy ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, want", [("nginx", "nginx"), ("", None)])
def test_port_busy_names_the_holder_or_says_the_name_is_not_seen(core_system, core_as, name, want):
    world = SshdWorld(core_system)
    world.set(busy={"8080": name})
    got = core_as("agent").call("host.port_busy", port=8080)
    assert got is not None and got.proc == want, got


def test_port_busy_of_a_free_port_is_none(core_system, core_as):
    SshdWorld(core_system)
    assert core_as("agent").call("host.port_busy", port=8080) is None


def test_sshd_on_its_own_port_is_busy_too(core_system, core_as):
    SshdWorld(core_system)
    got = core_as("agent").call("host.port_busy", port=22)
    assert got is not None and got.proc == "sshd", got


def test_port_busy_that_cannot_ask_is_a_refusal_not_a_free_port(core_system, core_as):
    core_system.program("ss", code=1, err="Cannot open netlink socket: Permission denied\n")
    err = core_as("agent").refused("host.port_busy", port=8080)
    outcome.assert_refusal(err, "failed", "exit", program="ss", code=1)


# ── sshd_listening: три исхода ───────────────────────────────────────────────
def test_listening_ports_are_the_sockets_of_the_real_sshd_in_ascending_order(core_system, core_as):
    SshdWorld(core_system).set(listening=[2222, 22])
    assert core_as("agent").call("host.sshd_listening") == (22, 2222)


def test_a_process_that_only_calls_itself_sshd_is_not_sshd(core_system, core_as):
    """Имя процесса подделывается: сокет держит бинарь не sshd (или не от root) — не порт sshd."""
    world = SshdWorld(core_system)
    world.set(listening=[], busy={})
    models.process(core_system, 4242, exe="/home/u/sshd", uid=1000, name="sshd")
    core_system.program("ss", handler=models.SS, state=[models.sock(22), models.sock(2222, "sshd", pid=4242)])
    models.process(core_system, models.SSHD_PID, exe="/usr/sbin/sshd", uid=0, name="sshd")
    assert core_as("agent").call("host.sshd_listening") == (22,)


def test_sshd_down_is_an_empty_answer(core_system, core_as):
    """Программы ответили, сокетов настоящего sshd нет, socket-активации нет — sshd не запущен."""
    SshdWorld(core_system).set(listening=[])
    assert core_as("agent").call("host.sshd_listening") == ()


def test_under_socket_activation_with_nothing_held_on_its_listen_ports_the_ports_come_from_the_dump(core_system,
                                                                                                     core_as):
    """Порт 2222 держит systemd, но в `Listen` ssh.socket его нет (drop-in перечитан, сокет не
    перезапущен, или это другой юнит) — факта о ssh.socket нет, порты из `sshd -T`."""
    world = SshdWorld(core_system, socket=True, main="Include /etc/ssh/sshd_config.d/*.conf\n")
    world.put("10-port.conf", "Port 2222\n")
    world.set(listening=[2222])
    assert core_as("agent").call("host.sshd_listening") == (2222,)


@pytest.mark.parametrize("program", ["ss", "sshd"])
def test_a_missing_program_is_unavailable_with_its_name_never_an_empty_answer(core_system, core_as, program):
    world = SshdWorld(core_system, socket=(program == "sshd"))
    if program == "sshd":
        world.set(listening=[])                       # ssh.socket ничего не держит — порты спрашиваются у sshd
    core_system.uninstall(program)
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "unavailable", "program", program=program)


def test_a_program_that_does_not_start_is_failed_spawn(core_system, core_as):
    SshdWorld(core_system)
    core_system.unstartable("ss")
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "spawn", program="ss")


def test_a_program_that_refuses_is_failed_exit_with_its_code_and_text(core_system, core_as):
    SshdWorld(core_system)
    core_system.program("ss", code=2, err="Cannot open netlink socket: Operation not permitted\n")
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "exit", program="ss", code=2)
    assert "netlink" in str(err.data.get("detail", "")), err


def test_a_refusal_on_the_socket_activation_path_is_a_refusal_not_no_ports(core_system, core_as):
    SshdWorld(core_system, socket=True).set(listening=[])   # ssh.socket ничего не держит — спрашивается sshd
    core_system.program("sshd", code=255, err="sshd: no hostkeys available\n", args=["-T"])
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "exit", program="sshd", code=255)


def test_a_program_that_never_answers_is_failed_timeout_and_is_killed(core_system, core_as, core_scaled):
    """Срок вышел — отказ по сроку, программа добита, вызов вернулся (а не завис).

    Программа — подставная через прогретый общий запускатель: свой новый исполняемый файл
    система при первом запуске проверяет сама, под нагрузкой полного прогона — дольше сжатого
    срока, и программа, снятая до своей первой строки, не дала бы проверить, добита ли она.
    Срок сжат не ниже `START_S` — запуск через запускатель в него укладывается. Программа глуха
    к SIGTERM: снять её может только SIGKILL службы хоста."""
    core_scaled(LISTEN_S)
    SshdWorld(core_system)
    core_system.program("ss", hang=True, ignore_term=True)
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "timeout", program="ss")
    runs = core_system.calls("ss")
    assert runs, "программа не запускалась"
    assert not any(alive(c.pid) for c in runs), "программа, не ответившая в срок, осталась жить"
    assert core_system.finished("ss") == []


# ── sshd_effective ───────────────────────────────────────────────────────────
def test_effective_ports_come_from_the_config_dump_in_its_order(core_system, core_as):
    SshdWorld(core_system, effective=[2222, 22])
    assert core_as("agent").call("host.sshd_effective") == (2222, 22)


@pytest.mark.parametrize("how", ["missing", "exit"])
def test_effective_ports_that_cannot_be_read_are_a_refusal_of_the_same_codes(core_system, core_as, how):
    SshdWorld(core_system)
    if how == "missing":
        core_system.uninstall("sshd")
        outcome.assert_refusal(core_as("agent").refused("host.sshd_effective"), "unavailable", "program",
                               program="sshd")
    else:
        core_system.program("sshd", code=255, err="Bad configuration option\n", args=["-T"])
        outcome.assert_refusal(core_as("agent").refused("host.sshd_effective"), "failed", "exit", program="sshd",
                               code=255)


# ── sshd_owner, omv_firewall_rules ───────────────────────────────────────────
def test_a_plain_config_has_no_owner(core_system, core_as):
    SshdWorld(core_system)
    core_system.uninstall("omv-confdbadm")
    got = core_as("agent").call("host.sshd_owner")
    assert got.kind == "" and got.files == (), got


def test_a_generator_header_in_a_dropin_names_a_generator_and_the_file(core_system, core_as):
    world = SshdWorld(core_system)
    core_system.uninstall("omv-confdbadm")
    world.put("50-managed.conf", "# This file is managed by Puppet. DO NOT EDIT.\nPort 22\n")
    got = core_as("agent").call("host.sshd_owner")
    assert got.kind == "generator", got
    assert "/etc/ssh/sshd_config.d/50-managed.conf" in {core_system.logical(f) for f in got.files}, got
    assert "managed by Puppet" in got.detail, got


def test_an_unreadable_config_is_read_by_what_could_be_read_not_refused(core_system, core_as):
    SshdWorld(core_system)
    core_system.uninstall("omv-confdbadm")
    core_system.unreadable(models.SSHD_MAIN)
    got = core_as("agent").call("host.sshd_owner")
    assert got.kind == "", got


def test_omv_firewall_rules_off_omv_are_zero(core_gateway, core_system, core_as):
    core_system.uninstall("omv-confdbadm")
    assert core_as("agent").call("host.omv_firewall_rules") == 0


def test_omv_firewall_rules_whose_database_does_not_answer_are_zero(core_gateway, core_system, core_as):
    core_system.program("omv-confdbadm", code=1, err="No such data model\n")
    assert core_as("agent").call("host.omv_firewall_rules") == 0


# ── socket-активация без сеанса: порт из сокетов ssh.socket ──────────────────
def _dumps(core_system):
    return [c for c in core_system.calls("sshd") if "-T" in c.argv]


def test_under_socket_activation_the_ports_are_the_sockets_of_ssh_socket_without_the_dump(core_system, core_as):
    world = SshdWorld(core_system, socket=True)
    core_system.file(f"{models.SSHD_SOCKET_DROPIN}/port.conf",
                     "[Socket]\nListenStream=\nListenStream=0.0.0.0:2222\nListenStream=[::]:2222\n")
    world.set(listening=[2222], addrs=[["0.0.0.0", 2222], ["[::]", 2222]])
    core_system.program("sshd", code=255, err="Missing privilege separation directory: /run/sshd\n", args=["-T"])
    assert core_as("agent").call("host.sshd_listening") == (2222,)
    assert _dumps(core_system) == [], "`sshd -T` спрошен, хотя порт держит сокет"


def test_a_socket_of_another_unit_or_of_a_fake_systemd_is_not_the_port_of_ssh_socket(core_system, core_as):
    """Сокеты systemd держит процесс 1 по всем socket-юнитам: в счёт идут только адреса ssh.socket,
    а держатель с именем systemd, но не процесс 1, — не systemd. Факта нет — порты из `sshd -T`,
    которые кто-то слушает."""
    SshdWorld(core_system, socket=True, effective=[2200, 2201])
    core_system.program("ss", handler=models.SS,
                        state=[models.sock(631, "systemd", pid=1), models.sock(22, "systemd", pid=4242),
                               models.sock(2200, "systemd", pid=4242)])
    assert core_as("agent").call("host.sshd_listening") == (2200,)
    assert len(_dumps(core_system)) == 1


def test_a_socket_reloaded_and_not_restarted_listens_on_nothing_whatever_the_config_says(core_system, core_as):
    """Смена порта убита после перечитки юнитов: ssh.socket «работает» и называет новый порт, конфиг — тоже, а не
    слушает никто. Ответ «слушает новый» объявил бы удачу при закрытом входе."""
    world = SshdWorld(core_system, socket=True, effective=[2222])
    core_system.file(f"{models.SSHD_SOCKET_DROPIN}/port.conf", "[Socket]\nListenStream=\nListenStream=0.0.0.0:2222\n")
    world.set(listening=[])
    assert core_as("agent").call("host.sshd_listening") == ()


def test_without_socket_activation_the_ports_come_from_sshd_alone(core_system, core_as):
    SshdWorld(core_system).set(listening=[2222])
    assert core_as("agent").call("host.sshd_listening") == (2222,)
    assert not [c for c in core_system.calls("systemctl") if "show" in c.argv], "сокет спрошен без socket-активации"


def test_a_refusal_of_the_socket_listen_read_is_a_refusal_not_the_dump(core_system, core_as):
    SshdWorld(core_system, socket=True)
    core_system.program("systemctl", code=1, err="Failed to connect to bus\n", args=["show"])
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "exit", program="systemctl", code=1)
    assert _dumps(core_system) == [], "отказ чтения сокета ушёл в `sshd -T`"


def _socket_on(core_system, world, pairs):
    lines = "".join(f"ListenStream={a}:{p}\n" for a, p in pairs)
    core_system.file(f"{models.SSHD_SOCKET_DROPIN}/port.conf", "[Socket]\nListenStream=\n" + lines)
    world.set(listening=sorted({p for _, p in pairs}), addrs=[list(x) for x in pairs])


def test_a_socket_on_several_ports_names_them_all_in_ascending_order(core_system, core_as):
    world = SshdWorld(core_system, socket=True, effective=[22])
    _socket_on(core_system, world, [("0.0.0.0", 2222), ("[::]", 2222), ("0.0.0.0", 2200)])
    assert core_as("agent").call("host.sshd_listening") == (2200, 2222)
    assert _dumps(core_system) == []


def test_a_socket_only_on_ipv6_still_names_its_port(core_system, core_as):
    world = SshdWorld(core_system, socket=True, effective=[22])
    _socket_on(core_system, world, [("[::]", 2222)])
    assert core_as("agent").call("host.sshd_listening") == (2222,)
    assert _dumps(core_system) == []
