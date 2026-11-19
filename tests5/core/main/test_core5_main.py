"""Сборка службы хоста по окружению (`core/main.py::assemble`): корень хоста и множитель сроков
стендов и тестов, пользователь агента, доверенный каталог конфигов AWG.

Цена ошибки: корень хоста, принятый «как получится» (относительный путь, нет каталога), —
служба хоста стенда читает и пишет настоящий хост; множитель сроков без нижнего края — сроки
в доли миллисекунды, и каждая программа «не отвечает»; агент от root — команды агента и
терминала не различить; каталог конфигов, куда пишет кто-то ещё, — директивы awg-quick от
чужого имени исполняются от root; каталог ключей подписи, принятый из окружения на настоящем
хосте, — выпуск чужой подписи ставится от root.
"""
from __future__ import annotations

import os
import tempfile

import pytest

from awgbot.core import main

from tests5.core.update import _make as up
from tests5.kit.core import assembly, outcome
from tests5.kit.core.system import AWG_DIR, CORE_STATE, SCRIPTS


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


# ── ключи подписи выпусков: каталог — только у стенда с подставным корнем ──────
def test_keys_named_on_the_real_root_refuse_the_start(core_env):
    """Каталог ключей, названный окружением на настоящем хосте, дал бы писателю окружения юнита
    ставить выпуски своей подписью: служба хоста не поднимается."""
    with pytest.raises(ValueError, match="AWG_CORE_KEYS"):
        main.settings({**core_env, "AWG_CORE_ROOT": "/", "AWG_CORE_KEYS": "/opt/awg-bot/awgbot/core/keys"})


def test_the_process_with_keys_named_on_the_real_root_exits_with_code_two(core_env, monkeypatch, capsys):
    monkeypatch.setattr(os, "environ", {**core_env, "AWG_CORE_ROOT": "/", "AWG_CORE_KEYS": "/opt/keys"})
    assert main.main() == 2
    assert "[awg-core] AWG_CORE_KEYS" in capsys.readouterr().err


@pytest.mark.parametrize("keys", ["relative/keys", "/opt/../keys", ""])
def test_keys_that_are_not_a_full_path_are_refused(core_env, keys):
    with pytest.raises(ValueError, match="AWG_CORE_KEYS"):
        _assemble({**core_env, "AWG_CORE_KEYS": keys})


def test_a_stand_takes_its_keys_from_the_named_directory_under_its_root(core_system, core_env, core_as):
    """Подпись тестовым ключом принята только потому, что стенд назвал каталог своих ключей."""
    up.installer(core_system)
    up.delivery(core_system, core_env)
    got = _apply_signed(core_as)
    assert got.signed is True and len(up.spawns(core_system)) == 1


def test_without_the_named_directory_the_keys_of_the_delivery_are_the_keys(core_system, core_as):
    """Каталог не назван — ключи самой поставки: тестовая подпись им неизвестна."""
    up.installer(core_system)
    outcome.assert_refusal(_apply_signed(core_as, refused=True), "denied", "unknown_key")
    assert up.spawns(core_system) == []


# ── настоящий корень под другим именем, доверенные каталоги ─────────────────
def _alias_of_the_host_root(tmp_path):
    alias = tmp_path / "host-root-alias"
    os.symlink(os.sep, alias)
    return str(alias)


def test_a_root_that_is_the_host_root_under_another_name_takes_no_keys(core_env, tmp_path):
    """Корень хоста узнаётся по устройству и узлу, а не строкой: ссылка на `/` (или его
    привязка) — настоящий хост, и каталог ключей из окружения ему не положен."""
    with pytest.raises(ValueError, match="AWG_CORE_KEYS"):
        main.settings({**core_env, "AWG_CORE_ROOT": _alias_of_the_host_root(tmp_path), "AWG_CORE_KEYS": "/opt/keys"})


def test_a_root_that_is_the_host_root_under_another_name_is_the_host_itself(core_env, tmp_path):
    assert main.settings({**core_env, "AWG_CORE_ROOT": _alias_of_the_host_root(tmp_path)}).root == "/"


@pytest.mark.parametrize("what", ["scripts", "state", "keys"])
def test_a_trusted_directory_writable_by_others_refuses_the_start(core_system, core_env, what):
    """Скрипты служба хоста запускает от root, из каталога состояния берёт модели с ключами, по
    каталогу ключей стенда принимает выпуски: каталог, куда пишет кто-то ещё, — отказ старта, как
    у каталога конфигов AWG."""
    path = {"scripts": SCRIPTS, "state": CORE_STATE, "keys": up.KEYS_DIR}[what]
    env = dict(core_env)
    if what == "keys":
        env[up.KEYS_ENV] = up.KEYS_DIR
    core_system.dir(path, 0o777)
    with pytest.raises(ValueError, match="запись"):
        _assemble(env)


@pytest.mark.parametrize("what", ["scripts", "state"])
def test_a_link_out_of_the_root_for_a_trusted_directory_refuses_the_start(core_system, core_env, tmp_path, what):
    path = {"scripts": SCRIPTS, "state": CORE_STATE}[what]
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    os.chmod(outside, 0o700)
    core_system.remove(path)
    core_system.link(path, str(outside))
    with pytest.raises(ValueError, match="корень"):
        _assemble(core_env)


def _apply_signed(core_as, *, refused=False):
    data = up.archive()
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        fd = os.dup(f.fileno())
    try:
        kw = dict(archive=fd, sig=up.sign(data), hold="", sha256=up.sha(data))
        caller = core_as("agent")
        return caller.refused("update.apply", **kw) if refused else caller.call("update.apply", **kw)
    finally:
        os.close(fd)
