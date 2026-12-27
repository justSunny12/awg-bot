"""Каталог /run/sshd перед проверками sshd: смена порта (`sshd -t`, `sshd -T`) и чтение порта запасным путём.

Цена ошибки: при socket-активации смена порта останавливает службу sshd, и каталог уходит вместе с ней; без
него `sshd -t` и `sshd -T` отказывают — вторая смена порта подряд без входа по SSH между ними отказывает на
проверке, а чтение порта запасным путём — «не узнать», и фильтр SSH-доступа не строится. Каталог, который уже
есть, — чужой (служба, администратор): его права, тронутые ботом, — правка чужого состояния.
"""
from __future__ import annotations

import pytest

from awgbot.common import timeouts
from awgbot.core.host.model import PORT_PUT_S
from awgbot.core.host.sshd import LISTEN_S
from awgbot.core.job.model import WAIT_MAX

from tests5.kit.core import models, outcome
from tests5.kit.core.models import SSHD_SOCKET_DROPIN, SshdWorld

RUN = "/run/sshd"


def _finish(agent, job):
    for _ in range(PORT_PUT_S // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            return got.ran
    raise AssertionError(f"задание {job} не кончилось за потолок {PORT_PUT_S} с")


def _move(core_as, port):
    agent = core_as("agent")
    job = agent.call("host.sshd_port_put", port=port).job
    return agent, job, _finish(agent, job)


@pytest.mark.parametrize("socket", [False, True])
def test_without_the_directory_it_is_made_before_the_checks_and_the_port_moves(core_system, core_as, socket):
    world = SshdWorld(core_system, socket=socket, privsep=True)
    _, _, ran = _move(core_as, 2222)
    outcome.assert_ran(ran, "ok", how="done")
    assert world.get()["listening"] == [2222], world.get()
    if not socket:                                   # при сокете служба остановлена — каталог ушёл с ней
        assert core_system.mode(RUN) == 0o755


def test_the_made_directory_has_the_mode_of_the_unit(core_system, core_as):
    """Каталог, заведённый перед проверкой, — 0755, как у `RuntimeDirectory=sshd`: проверка на нём
    прошла, а смена без перезапуска службы его не трогает."""
    SshdWorld(core_system, privsep=True, effective=[22])  # `sshd -T` назовёт прежний порт — отказ до перезапуска
    _, _, ran = _move(core_as, 2222)
    outcome.assert_ran(ran, "refused", why="sshd_effective")
    assert core_system.mode(RUN) == 0o755


def test_an_existing_directory_is_not_touched(core_system, core_as):
    world = SshdWorld(core_system, privsep=True)
    core_system.dir(RUN, 0o711)
    _, _, ran = _move(core_as, 2222)
    outcome.assert_ran(ran, "ok", how="done")
    assert world.get()["listening"] == [2222]
    assert core_system.mode(RUN) == 0o711, "права чужого каталога изменены"


def test_a_directory_that_cannot_be_made_leaves_the_check_refusing_and_the_files_back(core_system, core_as):
    world = SshdWorld(core_system, privsep=True)
    core_system.file("/run", "не каталог\n")       # каталогу негде лечь
    before = world.configs()
    _, _, ran = _move(core_as, 2222)
    outcome.assert_ran(ran, "refused", why="sshd_check")
    assert world.configs() == before, "файлы конфига не вернулись к прежним"
    assert world.get()["restarts"] == [], "перезапуск при непрошедшей проверке"


def test_two_moves_in_a_row_under_socket_activation_both_pass(core_system, core_as):
    world = SshdWorld(core_system, socket=True, privsep=True)
    core_system.dir(RUN)                             # служба sshd запущена — каталог есть
    _, _, ran = _move(core_as, 2222)
    outcome.assert_ran(ran, "ok", how="done")
    assert not core_system.path(RUN).exists(), "остановка службы не убрала каталог — сценарий не тот"
    _, _, ran = _move(core_as, 2223)
    outcome.assert_ran(ran, "ok", how="done")
    assert world.get()["listening"] == [2223], world.get()


def _held_by_a_stranger(core_system) -> None:
    """Порт 22 слушает не sshd и не процесс 1: факта о ssh.socket нет, порт подтверждает только `sshd -T`."""
    core_system.program("ss", handler=models.SS, state=[models.sock(22, "systemd", pid=4242)])


@pytest.mark.parametrize("call", ["host.sshd_listening", "host.sshd_effective"])
def test_the_fallback_read_of_the_port_makes_the_directory(core_system, core_as, call):
    """Держатель порта не узнан — порт из `sshd -T`; без каталога он отказал бы, и порт был бы «не узнать»."""
    SshdWorld(core_system, socket=True, privsep=True)
    _held_by_a_stranger(core_system)
    assert core_as("agent").call(call) == (22,)
    assert core_system.mode(RUN) == 0o755


# ── ssh.socket запущен или включён ───────────────────────────────────────────
@pytest.mark.parametrize("active, enabled", [(True, False), (False, True)])
def test_a_socket_unit_running_or_enabled_names_its_ports(core_system, core_as, active, enabled):
    SshdWorld(core_system, socket=True).set(socket_active=active, socket_enabled=enabled)
    assert core_as("agent").call("host.sshd_listening") == (22,)


def test_a_socket_unit_neither_running_nor_enabled_is_not_asked(core_system, core_as):
    SshdWorld(core_system, socket=True).set(socket_active=False, socket_enabled=False)
    assert core_as("agent").call("host.sshd_listening") == ()
    assert not [c for c in core_system.calls("sshd") if "-T" in c.argv]


def test_the_socket_is_asked_by_one_program(core_system, core_as):
    """Запущен, включён и адреса — одним `systemctl show`: программ подряд не больше, чем делит срок."""
    SshdWorld(core_system, socket=True)
    _held_by_a_stranger(core_system)
    assert core_as("agent").call("host.sshd_listening") == (22,)
    assert len(core_system.calls("systemctl")) == 1, [c.argv for c in core_system.calls("systemctl")]
    assert LISTEN_S * 3 + 6.0 <= timeouts.LOCAL_APPLY


def test_a_refusing_systemctl_show_is_a_refusal_not_no_ports(core_system, core_as):
    SshdWorld(core_system, socket=True).set(listening=[], socket_show_fail=True)
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "exit", program="systemctl", code=1)


def test_a_socket_unit_only_running_moves_the_port_through_its_dropin(core_system, core_as):
    """Путь смены — тем же правилом, что чтение: запущенный без включения сокет получает drop-in."""
    world = SshdWorld(core_system, socket=True)
    world.set(socket_enabled=False)
    _, _, ran = _move(core_as, 2222)
    outcome.assert_ran(ran, "ok", how="done")
    assert world.get()["listening"] == [2222], world.get()
    assert any(p.startswith(SSHD_SOCKET_DROPIN) for p in world.configs()), world.configs()
    assert world.get()["restarts"][-1] == "ssh.socket", world.get()


def test_a_refusing_systemctl_show_stops_the_move_with_the_files_back(core_system, core_as):
    world = SshdWorld(core_system, socket=True)
    world.set(socket_show_fail=True)
    before = world.configs()
    agent, job, ran = _move(core_as, 2222)
    outcome.assert_ran(ran, "refused", why="sshd_program")
    assert agent.call("host.port_put_result", job=job).program == "systemctl"
    assert world.configs() == before and world.get()["restarts"] == []
