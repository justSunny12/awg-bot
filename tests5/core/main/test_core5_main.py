"""Сборка службы хоста по окружению (`core/main.py::assemble`): корень хоста и множитель сроков
стендов и тестов, пользователь агента, доверенный каталог конфигов AWG.

Цена ошибки: корень хоста, принятый «как получится» (относительный путь, нет каталога), —
служба хоста стенда читает и пишет настоящий хост; множитель сроков без нижнего края — сроки
в доли миллисекунды, и каждая программа «не отвечает»; агент от root — команды агента и
терминала не различить; каталог конфигов, куда пишет кто-то ещё, — директивы awg-quick от
чужого имени исполняются от root.
"""
from __future__ import annotations

import os

import pytest

from tests5.kit.core import assembly
from tests5.kit.core.system import AWG_DIR


def _assemble(env):
    core = assembly.assemble(env)
    assembly.close(core)
    return core


@pytest.mark.parametrize("root", ["relative/root", "/no/such/root/for/awg-core"])
def test_a_root_that_is_not_a_full_path_of_a_directory_is_refused(core_env, root):
    with pytest.raises(ValueError, match="AWG_CORE_ROOT"):
        _assemble({**core_env, "AWG_CORE_ROOT": root})


@pytest.mark.parametrize("scale", ["0", "0.009", "1.5", "-1", "abc", "nan", ""])
def test_a_time_scale_outside_from_a_hundredth_to_one_is_refused(core_env, scale):
    with pytest.raises(ValueError, match="AWG_CORE_TIME_SCALE"):
        _assemble({**core_env, "AWG_CORE_TIME_SCALE": scale})


@pytest.mark.parametrize("scale", ["0.01", "0.5", "1"])
def test_a_time_scale_within_its_edges_is_taken(core_env, scale):
    assert assembly.dispatcher_of(_assemble({**core_env, "AWG_CORE_TIME_SCALE": scale})) is not None


def test_the_agent_is_never_root(core_env):
    with pytest.raises(ValueError, match="AWG_CORE_AGENT_UID"):
        _assemble({**core_env, "AWG_CORE_AGENT_UID": "0"})


def test_a_config_directory_writable_by_the_group_is_refused(core_system, core_env):
    core_system.dir(AWG_DIR, 0o775)
    with pytest.raises(ValueError, match="запись"):
        _assemble(core_env)


def test_a_config_directory_that_leads_out_of_the_root_is_refused(core_system, core_env, tmp_path):
    outside = tmp_path / "outside-awg"
    outside.mkdir(mode=0o700)
    os.chmod(outside, 0o700)
    core_system.remove(AWG_DIR)
    core_system.link(AWG_DIR, str(outside))
    with pytest.raises(ValueError, match="корень"):
        _assemble(core_env)


def test_paths_in_refusals_are_paths_of_the_host_not_of_the_stand(core_system, core_as):
    """Служба хоста видит хост под корнем: путь в отказе — путь хоста, а не каталога стенда."""
    core_system.unreadable("/etc/awg-bot/awg.state")
    err = core_as("agent").refused("host.awg_gen")
    assert err.data.get("path") == "/etc/awg-bot/awg.state", err
