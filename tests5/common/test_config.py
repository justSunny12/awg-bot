"""Пути установки и роль хоста (`common/config`): корни — из окружения или запасные, роль — из файла
окружения службы хоста; файл окружения прежних выпусков и настройки модулей модуль не читает.

Цена ошибки: команда терминала называет хост не той ролью или смотрит в чужую базу; импорт модуля
вливает в окружение процесса переменные прежнего файла окружения установки.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from awgbot.common import config
from tests5.common._declared import ROOT

_PROBE = ("import json, os, sys\n"
          "from awgbot.common import config\n"
          "print(json.dumps({'etc': str(config.ETC_DIR), 'data': str(config.DATA_DIR), 'db': str(config.DB_PATH),\n"
          "                  'env': str(config.CORE_ENV), 'probe': os.environ.get('AWG_PROBE_FROM_ENV_FILE'),\n"
          "                  'yaml': 'yaml' in sys.modules, 'ruamel': any(m.startswith('ruamel') for m in sys.modules),\n"
          "                  'names': sorted(n for n in dir(config) if n.isupper())}))\n")


def _import_with(tmp_path, **env: str) -> dict:
    base = {k: v for k, v in os.environ.items() if not k.startswith("AWG_BOT_")}
    r = subprocess.run([sys.executable, "-c", _PROBE], cwd=ROOT, capture_output=True, text=True, timeout=60,
                       env={**base, "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(tmp_path), **env})
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_the_roots_come_from_the_environment(tmp_path):
    got = _import_with(tmp_path, AWG_BOT_ETC_DIR=str(tmp_path / "etc"), AWG_BOT_DATA_DIR=str(tmp_path / "data"))
    assert got["etc"] == str(tmp_path / "etc") and got["data"] == str(tmp_path / "data")
    assert got["db"] == str(tmp_path / "data" / "bot.db")
    assert got["env"] == str(tmp_path / "etc" / "core" / "core.env")


def test_without_the_environment_the_roots_are_the_install_ones_or_the_repository_ones(tmp_path):
    got = _import_with(tmp_path)
    assert got["etc"] in ("/etc/awg-bot", str(ROOT / "conf"))
    assert got["data"] in ("/var/lib/awg-bot", str(ROOT / "data"))


def test_the_import_reads_no_environment_file_and_no_settings(tmp_path):
    env_file = tmp_path / "env"
    env_file.write_text("AWG_PROBE_FROM_ENV_FILE=1\n", encoding="utf-8")
    got = _import_with(tmp_path, AWG_BOT_ENV=str(env_file), AWG_BOT_ETC_DIR=str(tmp_path / "etc"))
    assert got["probe"] is None, "импорт влил в окружение переменные файла окружения"
    assert not got["yaml"] and not got["ruamel"], "импорт читает файлы настроек"
    assert got["names"] == ["BASE_DIR", "CORE_ENV", "DATA_DIR", "DB_PATH", "ETC_DIR", "ROLE_KEY"]


@pytest.fixture()
def core_env(tmp_path, monkeypatch):
    path = tmp_path / "core" / "core.env"
    path.parent.mkdir()
    monkeypatch.setattr(config, "CORE_ENV", path)
    return path


@pytest.mark.parametrize("text, role", [
    ("AWG_CORE_ROLE=gateway\n", "gateway"),
    ("# AWG_CORE_ROLE=server\n\nAWG_CORE_SOCK=/run/x\n AWG_CORE_ROLE = \"server\" \n", "server"),
    ("AWG_CORE_ROLE='gateway'\n", "gateway"),
    ("AWG_CORE_SOCK=/run/x\n", ""),
    ("", ""),
], ids=["plain", "comment-and-quotes", "single-quotes", "no-key", "empty"])
def test_the_role_is_read_from_the_host_service_environment_file(core_env, text, role):
    core_env.write_text(text, encoding="utf-8")
    assert config.role() == role


def test_without_the_file_the_role_is_unknown(core_env):
    assert config.role() == ""


def test_the_role_is_read_on_every_call(core_env):
    core_env.write_text("AWG_CORE_ROLE=server\n", encoding="utf-8")
    assert config.role() == "server"
    core_env.write_text("AWG_CORE_ROLE=gateway\n", encoding="utf-8")
    assert config.role() == "gateway"


def test_the_terminal_names_the_host_by_its_role_and_an_unknown_role_as_the_server(core_env):
    from tools import agentcli
    unknown = agentcli.where()
    core_env.write_text("AWG_CORE_ROLE=server\n", encoding="utf-8")
    server = agentcli.where()
    core_env.write_text("AWG_CORE_ROLE=gateway\n", encoding="utf-8")
    gateway = agentcli.where()
    assert gateway != server and unknown == server


@pytest.mark.parametrize("error", [PermissionError, IsADirectoryError, UnicodeDecodeError],
                         ids=["not-root", "directory", "not-utf8"])
def test_a_file_that_cannot_be_read_gives_an_unknown_role(monkeypatch, error):
    """Команда терминала не от root упирается в каталог core (0700): роль не узнать — пустая строка, а не
    трассировка."""
    class _Denied:
        def read_text(self, encoding: str = "utf-8") -> str:
            if error is UnicodeDecodeError:
                raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
            raise error("DUMMY")

    monkeypatch.setattr(config, "CORE_ENV", _Denied())
    assert config.role() == ""
