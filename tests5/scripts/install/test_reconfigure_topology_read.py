"""Мастер топологии перенастройки (awg-bot.sh `configure_topology`) и чтение живого сервера
(`awg_server_read`): порт и подсеть, которых нет в настройках, берутся из конфига интерфейса без
вопроса; подсеть настроек, расходящаяся с конфигом, остаётся с предупреждением; конфига нет — вопрос,
а скрипт сервера не зовётся вовсе.

Мастер исполняется настоящими функциями скрипта; вопросы (`ask`) и скрипт сервера — подставные:
вопрос пишет в журнал имя переменной и отвечает заранее заданным, скрипт — свои параметры и топологию,
как её печатает его ветка «сервер уже есть».

Цена ошибки: после обновления с удалением данных настройки — шаблон с пустым портом, а сервер стоит;
вопрос о порте давал человеку вписать в новые ссылки не тот порт, а чтение без проверки конфига
звало скрипт, который на этой ветке создаёт сервер.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, etc_globals, flat, put_core_env, sh_func

pytestmark = pytest.mark.unit

SRC = flat()
REAL = ("part_owner", "part_run", "part_read", "yaml_get", "yaml_get_in", "yaml_set", "awg_server_conf",
        "awg_server_read", "configure_topology")
SCRIPT_SAID = "DUMMY-SCRIPT-STDERR"
LIVE = ("AWG_IF=awg0\nCONF=x\nLISTEN_PORT=40001\nSUBNET_PREFIX=10.9.1\nSUBNET_CIDR=10.9.1.0/24\n"
        "SERVER_ADDR=10.9.1.1\nCREATED=0\n")


def _settings(port: str, prefix: str) -> str:
    return ("awg:\n  interface: \"awg0\"\nnetwork:\n"
            f"  subnet_prefix: \"{prefix}\"\n  subnet_cidr: \"\"\n  server_host: \"192.0.2.10\"\n"
            f"  server_port: {port}\n  server_name: \"DUMMY\"\n")


def _run(tmp_path: Path, *, port: str = "", prefix: str = "10.9.1", live: bool = True,
         init_rc: int = 0) -> tuple[subprocess.CompletedProcess, list[str], str, list[str]]:
    """`port`, `prefix` — значения в настройках агента (пусто — нет); `live` — лежит ли конфиг интерфейса
    настроек; `init_rc` — исход скрипта сервера. Возвращает (прогон, журнал вопросов и строк, настройки,
    вызовы скрипта)."""
    etc = tmp_path / "etc"
    (etc / "agent").mkdir(parents=True)
    app = etc / "agent" / "network.yaml"
    app.write_text(_settings(port, prefix), encoding="utf-8")
    awg_dir = tmp_path / "awg"
    awg_dir.mkdir()
    if live:
        (awg_dir / "awg0.conf").write_text("[Interface]\nListenPort = 40001\nAddress = 10.9.1.1/24\n", encoding="utf-8")
    put_core_env(etc, "server", AWG_CORE_AWG_DIR=str(awg_dir))
    inst = tmp_path / "opt"
    (inst / "install").mkdir(parents=True)
    calls = tmp_path / "init.log"
    (inst / "install" / "awg-server-init.sh").write_text(
        f"#!/bin/bash\necho \"$AWG_IF $AWG_QUICK_DIR\" >> \"{calls}\"\necho \"$*\" >> \"{calls}.args\"\n"
        f"echo {SCRIPT_SAID} >&2\nprintf '%s' '{LIVE}'\nexit {init_rc}\n",
        encoding="utf-8")
    log = tmp_path / "said.log"
    prog = "\n".join([
        "set -euo pipefail", etc_globals(tmp_path, etc=etc), f'INSTALL_DIR="{inst}"; AWG_CONF_DEFAULT="{tmp_path / "none"}"',
        'AGENT_USER=nobody-DUMMY; BOT_USER=nobody-DUMMY',
        f'die() {{ echo "DIE $*" >> "{log}"; exit 1; }}; ok() {{ :; }}; log() {{ :; }}',
        f'warn() {{ echo "WARN $*" >> "{log}"; }}',
        f'ask() {{ echo "ASK $1" >> "{log}"; local v; case "$1" in port) v=40000 ;; prefix) v=10.7.1 ;; '
        '*) v="${3:-DUMMY}" ;; esac; printf -v "$1" "%s" "$v"; }',
        core_funcs(SRC), *(sh_func(SRC, n) for n in REAL), "configure_topology"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    read = lambda p: p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    return r, read(log), app.read_text(encoding="utf-8"), read(calls)


def _value(text: str, key: str) -> str:
    line = next(ln for ln in text.splitlines() if ln.strip().startswith(key + ":"))
    return line.split(":", 1)[1].strip().strip('"')


def test_an_empty_port_is_taken_from_the_live_config_without_a_question(tmp_path):
    r, said, app, calls = _run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert "ASK port" not in said and "ASK prefix" not in said, said
    assert _value(app, "server_port") == "40001", app
    assert calls == [f"awg0 {tmp_path / 'awg'}"], "скрипт позван не на интерфейс и каталог настроек"
    assert not [s for s in said if s.startswith("WARN")], said


def test_an_empty_subnet_is_taken_from_the_live_config(tmp_path):
    r, said, app, _ = _run(tmp_path, port="40001", prefix="")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ASK prefix" not in said, said
    assert _value(app, "subnet_prefix") == "10.9.1" and _value(app, "subnet_cidr") == "10.9.1.0/24", app


@pytest.mark.parametrize("key, port, prefix, kept", [("subnet_prefix", "", "10.8.1", "10.8.1"),
                                                  ("server_port", "40002", "10.9.1", "40002")],
                         ids=["subnet", "port"])
def test_a_setting_apart_from_the_live_config_stays_with_a_warning(tmp_path, key, port, prefix, kept):
    r, said, app, _ = _run(tmp_path, port=port, prefix=prefix)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _value(app, key) == kept, app
    warned = [s for s in said if s.startswith("WARN")]
    live = "10.9.1" if key == "subnet_prefix" else "40001"
    assert len(warned) == 1 and live in warned[0] and kept in warned[0], said
    assert not [s for s in said if s in ("ASK port", "ASK prefix")], said


def test_without_the_config_the_port_is_asked_and_the_server_script_is_not_run(tmp_path):
    r, said, app, calls = _run(tmp_path, live=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == [], "без конфига скрипт сервера позван — на этой ветке он создаёт сервер"
    assert "ASK port" in said and _value(app, "server_port") == "40000", said


def test_a_failed_read_asks_as_without_a_config(tmp_path):
    r, said, app, calls = _run(tmp_path, init_rc=1)
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls and "ASK port" in said and _value(app, "server_port") == "40000", said


def test_the_read_runs_the_script_in_read_mode_and_keeps_its_lines_out_of_the_wizard(tmp_path):
    r, said, _, calls = _run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls, "скрипт сервера не позван"
    assert (tmp_path / "init.log.args").read_text(encoding="utf-8").split() == ["--read"], \
        "чтение позвало скрипт не в режиме чтения: исчезни конфиг, он создал бы сервер"
    assert SCRIPT_SAID not in r.stdout + r.stderr, "строка скрипта о готовом сервере — посреди вопросов мастера"


def test_the_config_is_checked_once_and_the_read_takes_what_was_found():
    from tests5.scripts._parts import CLI, _func
    read = _func(CLI, "awg_server_read")
    code = [ln for ln in read.splitlines()[1:] if not ln.strip().startswith("#")]
    assert not [ln for ln in code if "awg_server_conf" in ln], "чтение проверяет конфиг второй раз"
    ensure = _func(CLI, "ensure_awg_server")
    assert 'awg_server_read "$at"' in ensure, ensure
