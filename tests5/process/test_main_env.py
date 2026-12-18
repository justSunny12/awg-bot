"""Окружение юнита агента → настройки процесса: каждая переменная, отказы со словом переменной, умолчания путей —
те же, что у службы хоста; негодное окружение — код 2 и ничего не создано."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from awgbot.agent import main, serve as agent_serve
from awgbot.core import main as core_main
from awgbot.core.os.base import Paths

OTHER_UID = os.geteuid() + 4321


def env(**over: str) -> dict[str, str]:
    return {"AWG_AGENT_ROLE": "server", "AWG_AGENT_BOT_UID": str(OTHER_UID), **over}


def test_every_variable_reaches_the_process_settings():
    got = main.settings(env(AWG_AGENT_ROLE="gateway", AWG_AGENT_SOCK="/t/run/a.sock", AWG_AGENT_CORE_SOCK="/t/c.sock",
                            AWG_AGENT_DATA="/t/data/", AWG_AGENT_ETC="/t/etc", AWG_AGENT_SOCK_GID="1234"))
    assert got == main.Settings(role="gateway", sock="/t/run/a.sock", core_sock="/t/c.sock", data=Path("/t/data"),
                                etc=Path("/t/etc"), bot_uid=None, sock_gid=1234)


def test_the_defaults_are_the_host_service_defaults():
    got = main.settings(env())
    paths = Paths()
    assert str(got.data) == paths.agent_data, "каталог данных агента — не тот, куда служба хоста пишет его метки"
    assert str(got.etc) == os.path.dirname(paths.agent_conf), "каталог частей — не родитель каталога настроек агента"
    core = core_main.settings({"AWG_CORE_ROLE": "server", "AWG_CORE_AGENT_UID": str(OTHER_UID)})
    assert got.core_sock == core.sock, "агент ищет службу хоста не на её сокете"
    assert got.sock == agent_serve.SOCK and got.sock_gid is None


def test_the_role_has_no_default():
    with pytest.raises(ValueError) as e:
        main.settings({"AWG_AGENT_BOT_UID": str(OTHER_UID)})
    assert "AWG_AGENT_ROLE" in str(e.value)


@pytest.mark.parametrize("key, bad", [
    ("AWG_AGENT_ROLE", "client"), ("AWG_AGENT_ROLE", ""),
    ("AWG_AGENT_SOCK", "run/agent.sock"), ("AWG_AGENT_CORE_SOCK", "/run/../core.sock"),
    ("AWG_AGENT_DATA", "data"), ("AWG_AGENT_ETC", "/etc//awg-bot"),
    ("AWG_AGENT_BOT_UID", "-5"), ("AWG_AGENT_BOT_UID", "x"), ("AWG_AGENT_BOT_UID", "0"),
    ("AWG_AGENT_BOT_UID", str(os.geteuid())), ("AWG_AGENT_BOT_UID", "1" * 11),
    ("AWG_AGENT_SOCK_GID", "-1"), ("AWG_AGENT_SOCK_GID", "group"),
])
def test_a_bad_value_is_refused_by_the_name_of_its_variable(key, bad):
    with pytest.raises(ValueError) as e:
        main.settings(env(**{key: bad}))
    assert key in str(e.value)


def test_the_bot_user_is_found_by_name_when_not_named(monkeypatch):
    monkeypatch.setattr(main.pwd, "getpwnam", lambda name: SimpleNamespace(pw_uid=OTHER_UID + 1, pw_gid=4242)
                        if name == main.BOT_USER else (_ for _ in ()).throw(KeyError(name)))
    assert main.settings({"AWG_AGENT_ROLE": "server"}).bot_uid == OTHER_UID + 1


def test_no_bot_user_on_the_host_means_no_bot_class(monkeypatch):
    def missing(name):
        raise KeyError(name)
    monkeypatch.setattr(main.pwd, "getpwnam", missing)
    assert main.settings({"AWG_AGENT_ROLE": "server"}).bot_uid is None


def test_a_bad_environment_is_code_2_in_one_line_and_creates_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AWG_AGENT_ROLE", raising=False)
    monkeypatch.setenv("AWG_AGENT_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("AWG_AGENT_ETC", str(tmp_path / "etc"))
    monkeypatch.setenv("AWG_AGENT_SOCK", str(tmp_path / "run" / "agent.sock"))
    assert main.main() == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("[awg-agent] AWG_AGENT_ROLE"), err
    assert list(tmp_path.iterdir()) == [], "отказ окружения что-то создал"


# ── группа сокета, пределы чисел, слова отказов ─────────────────────────────

def _bot_named(monkeypatch, uid, gid=4242):
    monkeypatch.setattr(main.pwd, "getpwnam", lambda name: SimpleNamespace(pw_uid=uid, pw_gid=gid)
                        if name == main.BOT_USER else (_ for _ in ()).throw(KeyError(name)))


def _no_entry(monkeypatch):
    def missing(key):
        raise KeyError(key)
    monkeypatch.setattr(main.pwd, "getpwnam", missing)
    monkeypatch.setattr(main.pwd, "getpwuid", missing)


def test_the_socket_group_is_the_main_group_of_the_bot_user(monkeypatch):
    _bot_named(monkeypatch, OTHER_UID + 1)
    assert main.settings({"AWG_AGENT_ROLE": "server"}).sock_gid == 4242
    assert main.settings({"AWG_AGENT_ROLE": "server", "AWG_AGENT_SOCK_GID": "77"}).sock_gid == 77
    monkeypatch.setattr(main.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_uid=uid, pw_gid=99))
    assert main.settings(env()).sock_gid == 99, "у названного uid бота группа сокета — не его основная"


def test_without_the_bot_in_the_accounts_the_socket_group_is_the_process_group(monkeypatch):
    _no_entry(monkeypatch)
    assert main.settings({"AWG_AGENT_ROLE": "server"}).sock_gid is None
    assert main.settings(env()).sock_gid is None


@pytest.mark.parametrize("key", ["AWG_AGENT_BOT_UID", "AWG_AGENT_SOCK_GID"])
def test_an_id_past_the_system_range_is_refused(key, monkeypatch):
    _no_entry(monkeypatch)
    with pytest.raises(ValueError) as e:
        main.settings(env(**{key: str(2 ** 32 - 1)}))
    assert key in str(e.value)
    assert main.settings(env(**{key: str(2 ** 32 - 2)})) is not None


def test_a_role_not_given_is_named_so_not_as_none():
    with pytest.raises(ValueError) as e:
        main.settings({"AWG_AGENT_BOT_UID": str(OTHER_UID)})
    assert "None" not in str(e.value)
    with pytest.raises(ValueError) as e:
        core_main.settings({"AWG_CORE_AGENT_UID": str(OTHER_UID)})
    assert "AWG_CORE_ROLE" in str(e.value) and "None" not in str(e.value)


@pytest.mark.parametrize("uid", [0, os.geteuid()])
def test_a_bot_found_by_name_is_refused_by_its_name_not_by_a_variable(uid, monkeypatch):
    _bot_named(monkeypatch, uid)
    with pytest.raises(ValueError) as e:
        main.settings({"AWG_AGENT_ROLE": "server"})
    assert main.BOT_USER in str(e.value) and "AWG_AGENT_BOT_UID" not in str(e.value)


def test_gateway_does_not_read_bot_account(monkeypatch):
    def forbidden(*args):
        raise AssertionError("на шлюзе запрошена учётная запись бота")

    monkeypatch.setattr(main.pwd, "getpwnam", forbidden)
    monkeypatch.setattr(main.pwd, "getpwuid", forbidden)
    got = main.settings(env(AWG_AGENT_ROLE="gateway"))
    assert got.bot_uid is None and got.sock_gid is None
