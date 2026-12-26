"""Мастер топологии (awg-bot.sh `configure_topology`): имя сервера в ссылках с `"` или `\\`.

Имя ложится в настройки агента в двойных кавычках как есть: своя кавычка или обратная косая ломают файл
целиком, и агент после запуска берёт умолчания для всех его ключей — новые конфигурации пользователям
выходят не с теми адресом и портом, пока файл не исправят руками. Такое имя отвергается, вопрос задаётся
снова. Мастер — настоящие функции скрипта; вопросы (`ask`) — подставные: имя — ответами по порядку,
прочие — умолчанием вопроса. Обвязка — tests5/scripts/install/test_reconfigure_topology_read.py.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from tests5.kit.shell import core_funcs, etc_globals, flat, put_core_env, sh_func
from tests5.scripts.install.test_install_server_host_ask import _install_dir

pytestmark = pytest.mark.unit

SRC = flat()
REAL = ("part_owner", "part_run", "part_read", "yaml_get", "yaml_get_in", "yaml_set", "awg_server_conf",
        "awg_server_read", "bot_tool", "host_ask", "configure_topology")
WORDS = 'WARN в имени сервера нельзя " и \\ — повтори'


def _run(tmp_path: Path, names: tuple[str, ...], *, before: str = "DUMMY") -> tuple[subprocess.CompletedProcess, list[str], str]:
    """`names` — ответы на вопрос имени по порядку (кончились — Enter); `before` — имя в настройках до мастера.
    Возвращает (прогон, журнал вопросов и строк, настройки)."""
    etc = tmp_path / "etc"
    (etc / "agent").mkdir(parents=True)
    app = etc / "agent" / "network.yaml"
    # имя — как его оставил бы прежний мастер: в кавычках как есть
    app.write_text('awg:\n  interface: "awg0"\nnetwork:\n  subnet_prefix: "10.9.1"\n  subnet_cidr: ""\n'
                   f'  server_host: "192.0.2.10"\n  server_port: 40001\n  server_name: "{before}"\n', encoding="utf-8")
    put_core_env(etc, "server", AWG_CORE_AWG_DIR=str(tmp_path / "awg"))
    (tmp_path / "awg").mkdir()
    inst = _install_dir(tmp_path)
    answers = tmp_path / "names"
    answers.write_text("".join(n + "\n" for n in names), encoding="utf-8")
    log = tmp_path / "said.log"
    prog = "\n".join([
        "set -euo pipefail", f'exec 7<"{answers}"', etc_globals(tmp_path, etc=etc),
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"; AWG_CONF_DEFAULT="{tmp_path / "none"}"',
        'AGENT_USER=nobody-DUMMY; BOT_USER=nobody-DUMMY',
        f'die() {{ echo "DIE $*" >> "{log}"; exit 1; }}; ok() {{ :; }}; log() {{ :; }}',
        f'warn() {{ echo "WARN $*" >> "{log}"; }}',
        'ip() { return 1; }',
        # имя — ответами по порядку; шестой вопрос имени — повтор не кончается: обрыв вместо зависания
        f'ask() {{ local v; if [[ $1 == srv_name ]]; then echo "ASK srv_name [${{3:-}}]" >> "{log}"; '
        'n=$((${n:-0} + 1)); [[ $n -le 5 ]] || exit 3; IFS= read -r v <&7 || v=""; v="${v:-${3:-}}"; '
        'else v="${3:-DUMMY}"; fi; printf -v "$1" "%s" "$v"; }',
        core_funcs(SRC), *(sh_func(SRC, n) for n in REAL), "configure_topology"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    said = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, said, app.read_text(encoding="utf-8")


@pytest.mark.parametrize("bad", ['Сервер "Альфа"', "Сервер\\1"], ids=["quote", "backslash"])
def test_a_name_with_a_quote_or_backslash_is_asked_again_and_the_file_stays_whole(tmp_path, bad):
    r, said, app = _run(tmp_path, (bad, "Сервер Альфа"))
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    asked = [s for s in said if s.startswith("ASK srv_name")]
    assert len(asked) == 2, f"имя с кавычкой или косой принято без повтора: {said}"
    assert said.count(WORDS) == 1, said
    parsed = yaml.safe_load(app)                   # файл разбирается целиком
    assert parsed["network"]["server_name"] == "Сервер Альфа", app
    assert parsed["network"]["server_port"] == 40001 and parsed["network"]["server_host"] == "192.0.2.10", app


def test_a_good_name_is_taken_with_no_repeat(tmp_path):
    r, said, app = _run(tmp_path, ("Сервер Альфа",))
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert [s for s in said if s.startswith("ASK srv_name")] == ["ASK srv_name [DUMMY]"], said
    assert not [s for s in said if s.startswith("WARN")], said
    assert yaml.safe_load(app)["network"]["server_name"] == "Сервер Альфа"


def test_a_bad_name_in_the_settings_is_not_offered_again_as_the_default(tmp_path):
    """Имя с кавычкой уже в настройках (вписано руками) — Enter на нём не принимается, а повтор предлагает
    «Сервер 1», а не то же негодное: иначе Enter крутил бы вопрос без конца."""
    r, said, app = _run(tmp_path, ("", ""), before='Сервер "Альфа"')
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    asked = [s for s in said if s.startswith("ASK srv_name")]
    assert asked == ['ASK srv_name [Сервер "Альфа"]', "ASK srv_name [Сервер 1]"], said
    assert yaml.safe_load(app)["network"]["server_name"] == "Сервер 1", app
