"""Исполнение программ службой хоста (`core/os` — закрытая техника; видно через операции):
программа ищется только в системных каталогах, получает чистое окружение и ни одного
дескриптора службы хоста, вход — только названный.

Цена ошибки: служба хоста работает от root. `PATH` процесса, по которому ищется программа, —
любой, кто правит окружение юнита, подсовывает свою `ss` или `systemctl` и исполняет код от
root; унаследованное окружение несёт программе переменные службы хоста (пути, номер
пользователя агента) и локаль, ломающую разбор вывода; дескриптор сокета службы хоста у
программы — доступ к операциям в обход классов.
"""
from __future__ import annotations

import os

from tests5.kit.core import outcome
from tests5.kit.core.models import SshdWorld
from tests5.kit.core.system import alive


def test_the_program_gets_a_clean_environment_without_the_host_service_variables(core_system, core_as,
                                                                                  monkeypatch):
    monkeypatch.setenv("AWG_TEST_LEAK", "DUMMY-secret")
    monkeypatch.setenv("LANG", "ru_RU.UTF-8")
    SshdWorld(core_system)
    core_as("agent").call("host.sshd_listening")
    [call] = core_system.calls("ss")[:1]
    assert "AWG_TEST_LEAK" not in call.env, call.env
    assert not [k for k in call.env if k.startswith("AWG_CORE_")], f"окружение службы хоста ушло программе: {call.env}"
    assert call.env.get("LANG") != "ru_RU.UTF-8", "локаль процесса ушла программе — разбор вывода зависит от неё"


def test_the_program_is_not_searched_in_the_path_of_the_process(core_system, core_as, monkeypatch):
    """Программы нет в каталогах хоста — её нет, даже если она есть в `PATH` процесса."""
    SshdWorld(core_system)
    core_system.uninstall("ss")
    impostor = core_system.program_at("/opt/impostor-bin/ss").parent
    monkeypatch.setenv("PATH", f"{impostor}{os.pathsep}{os.environ.get('PATH', '')}")
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "unavailable", "program", program="ss")
    assert core_system.calls("ss") == [], "запущена программа из PATH процесса"


def test_no_descriptor_of_the_host_service_reaches_the_program(core_system, core_as):
    SshdWorld(core_system)
    core_as("agent").call("host.sshd_listening")
    assert all(c.fds == () for c in core_system.calls()), [(c.prog, c.fds) for c in core_system.calls()]


def test_a_program_without_named_input_reads_nothing(core_system, core_as):
    SshdWorld(core_system)
    core_as("agent").call("host.sshd_listening")
    assert core_system.calls("ss")[0].stdin == b""


def test_a_long_error_text_reaches_the_refusal_capped_as_system_text(core_system, core_as):
    SshdWorld(core_system)
    core_system.program("ss", code=1, err="x" * 5000 + "\n")
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "exit", program="ss", code=1)
    assert 0 < len(str(err.data.get("detail", ""))) <= 1000, len(str(err.data.get("detail", "")))


def test_output_over_the_limit_is_a_refusal_and_the_program_is_killed(core_system, core_as, monkeypatch):
    """Вывод программы служба хоста держит в памяти: программа, которая пишет без конца (или
    подложенный ей вход раздул вывод), получает отказ общей формы и снимается, а не съедает
    память root до срока."""
    from awgbot.core.os import host as core_host
    monkeypatch.setattr(core_host, "OUT_MAX", 64 * 1024)
    SshdWorld(core_system)
    core_system.program("ss", handler="tests5.core.os._flood:flood")
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "output", program="ss")
    [call] = core_system.calls("ss")[:1]
    assert not alive(call.pid), "программа с выводом сверх предела осталась жить"


def test_output_within_the_limit_is_read_whole(core_system, core_as, monkeypatch):
    from awgbot.core.os import host as core_host
    monkeypatch.setattr(core_host, "OUT_MAX", 64 * 1024)
    SshdWorld(core_system)
    core_system.program("ss", code=1, err="y" * (60 * 1024) + "\n")
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "exit", program="ss", code=1)
