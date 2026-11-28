"""Мелочи awg-bot.sh на свежем хосте: юнит бота без файла окружения, `awg-bot status` про
стоящий неактивный юнит, вопрос файервола без терминала, запись значения в шаблон настроек.

Функции гоняются bash'ем из настоящего скрипта; systemctl и файервол — подставные функции.

Цена ошибки: юнит бота без токена после каждой перезагрузки крутил отказ запуска каждые
5 с; `status` пугал «юнит не найден» про стоящий юнит; установка без терминала печатала
«No such device or address»; комментарии шаблона у записанных ключей пропадали.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, etc_globals, flat, put_core_env
from tests5.scripts._parts import _func

pytestmark = pytest.mark.unit

SRC = flat()


def _bash(prog: str, *, path: str = "/usr/bin:/bin", **kw) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": path}, **kw)


# ── юнит бота без файла окружения ───────────────────────────────────────────

def _units(tmp_path: Path) -> tuple[str, str, str]:
    put_core_env(tmp_path / "etc", "server")
    unit = tmp_path / "awg-bot.service"
    prog = "\n".join([
        "set -euo pipefail", f'UNIT_PATH="{unit}"', core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        'INSTALL_DIR="/opt/awg-bot"; SELF_LINK="/usr/local/bin/awg-bot"; DATA_DIR="/var/lib/awg-bot"',
        "log() { :; }; warn() { :; }; systemctl() { :; }", core_funcs(SRC),
        *(_func(SRC, n) for n in ("install_role", "is_gateway_role", "install_unit")),
        "install_unit", 'printf "%s\\n%s\\n" "$CORE_UNIT_PATH" "$BOT_ENV"'])
    r = _bash(prog)
    assert r.returncode == 0, r.stderr
    core_path, bot_env = r.stdout.splitlines()[-2:]
    return unit.read_text(encoding="utf-8"), Path(core_path).read_text(encoding="utf-8"), bot_env


def test_the_bot_unit_is_skipped_without_its_environment_file(tmp_path):
    bot, core, bot_env = _units(tmp_path)
    head = bot.split("[Service]", 1)[0]
    assert f"ConditionPathExists={bot_env}" in head.splitlines(), bot
    assert f"EnvironmentFile={bot_env}" in bot, "условие — не о том файле, что читает юнит"
    assert "ConditionPathExists" not in core, "служба хоста стартует и без токена бота"


# ── awg-bot status ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("rc, warned", [(0, False), (3, False), (4, True)], ids=["active", "inactive", "no-unit"])
def test_status_says_the_unit_is_missing_only_when_systemd_does_not_know_it(tmp_path, rc, warned):
    prog = "\n".join([
        "set -euo pipefail", f'INSTALL_DIR=/opt/awg-bot; ETC_DIR=/etc/awg-bot; DATA_DIR=/var/lib/awg-bot',
        f'SERVICE=awg-bot; CORE_SERVICE=awg-core; CORE_UNIT_PATH="{tmp_path}/none.service"',
        'warn() { echo "WARN $*"; }',
        f'systemctl() {{ echo "awg-bot.service - AmneziaWG Telegram bot"; return {rc}; }}',
        _func(SRC, "cmd_status"), "cmd_status"])
    r = _bash(prog)
    assert r.returncode == 0, r.stderr
    assert ("WARN" in r.stdout) is warned, r.stdout
    assert "AmneziaWG Telegram bot" in r.stdout


# ── вопрос файервола без терминала ──────────────────────────────────────────

def test_the_firewall_question_without_a_terminal_takes_the_default_silently(tmp_path):
    calls = tmp_path / "calls.log"
    prog = "\n".join([
        "set -euo pipefail", 'log() { echo "LOG $*"; }; warn() { echo "WARN $*"; }',
        f'firewall_tool() {{ echo "firewall $*" >> "{calls}"; }}',
        # «${ans,,}» — bash 4+, на машине прогона может стоять 3.2; ответ без терминала пуст,
        # и регистр ему безразличен
        _func(SRC, "optional_steps").replace("${ans,,}", "${ans}"), "optional_steps", "echo DONE"])
    # свой сеанс без управляющего терминала — как установка из трубы кита
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, start_new_session=True,
                       env={"PATH": "/usr/bin:/bin", "SSH_CONNECTION": "192.0.2.10 50000 192.0.2.1 22"})
    assert r.returncode == 0 and r.stdout.rstrip().endswith("DONE"), r.stdout + r.stderr
    assert "/dev/tty" not in r.stderr and r.stderr.strip() == "", r.stderr
    assert not calls.exists(), "без ответа файервол не трогается"
    assert "WARN" not in r.stdout


# ── запись значения в шаблон настроек ───────────────────────────────────────

def _sed_shim(bin_dir: Path) -> None:
    """BSD sed не понимает `-i -E` так, как пишет скрипт под GNU."""
    bin_dir.mkdir()
    sed = bin_dir / "sed"
    sed.write_text('#!/bin/sh\nif /usr/bin/sed --version >/dev/null 2>&1; then exec /usr/bin/sed "$@"; fi\n'
                   'if [ "$1" = "-i" ] && [ "$2" = "-E" ]; then shift 2; exec /usr/bin/sed -i "" -E "$@"; fi\n'
                   'exec /usr/bin/sed "$@"\n', encoding="utf-8")
    sed.chmod(0o755)


def _set(tmp_path: Path, text: str, *pairs: tuple[str, str]) -> str:
    f = tmp_path / "network.yaml"
    f.write_text(text, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    if not bin_dir.exists():
        _sed_shim(bin_dir)
    sets = "\n".join(f"yaml_set \"{f}\" {k} '{v}'" for k, v in pairs)
    r = _bash("\n".join(["set -euo pipefail", 'die() { echo "DIE $*" >&2; exit 1; }',
                         etc_globals(tmp_path, etc=tmp_path / "etc"), "AGENT_USER=awg-agent; BOT_USER=awg-bot",
                         _func(SRC, "part_owner"), _func(SRC, "yaml_set"), sets]),
              path=f"{bin_dir}:/usr/bin:/bin")
    assert r.returncode == 0, r.stderr
    return f.read_text(encoding="utf-8")


def test_writing_a_value_keeps_the_comment_of_the_line(tmp_path):
    text = ("network:\n"
            "  server_host:                     # внешний адрес сервера\n"
            "  server_port:                     # порт сервера\n"
            '  server_name: "Сервер 1"          # описание в приложении\n'
            "  interface: awg0\n")
    out = _set(tmp_path, text, ("server_host", '"203.0.113.5"'), ("server_port", "51820"),
               ("server_name", '"Сервер 2"'), ("interface", '"awg1"'))
    assert out.splitlines() == [
        "network:",
        '  server_host: "203.0.113.5"       # внешний адрес сервера',
        "  server_port: 51820               # порт сервера",
        '  server_name: "Сервер 2"          # описание в приложении',
        '  interface: "awg1"',
    ], out


def _col(line: str) -> int:
    return line.index("#")


def test_the_comment_column_stays_while_the_value_fits_and_one_space_when_it_does_not(tmp_path):
    text = "".join(f"{head.ljust(34)}# {note}\n" for head, note in (
        ("  server_host:", "адрес"), ("  server_port: 1", "порт"), ("  server_name: x", "имя")))
    before = text.splitlines()
    out = _set(tmp_path, text, ("server_host", '"203.0.113.5"'), ("server_port", "51820"),
               ("server_name", '"' + "x" * 40 + '"')).splitlines()
    assert _col(out[0]) == _col(before[0]) and _col(out[1]) == _col(before[1]), out
    assert out[2] == '  server_name: "' + "x" * 40 + '" # имя', out


def test_the_column_is_counted_in_letters_not_bytes(tmp_path):
    """Прогон без локали (C): кириллица в значении — по два байта на знак, колонка — в знаках."""
    text = '  server_name: "Сервер 1"          # имя\n'
    out = _set(tmp_path, text, ("server_name", '"Сервер 12"')).splitlines()
    assert _col(out[0]) == _col(text), out
    assert out[0].startswith('  server_name: "Сервер 12" '), out


def test_every_line_of_the_key_is_set_and_a_missing_final_newline_stays_missing(tmp_path):
    text = "a:\n  conf_dir: /x    # раз\nb:\n  conf_dir: /y"
    out = _set(tmp_path, text, ("conf_dir", "/z"))
    assert out == "a:\n  conf_dir: /z    # раз\nb:\n  conf_dir: /z", repr(out)


def test_a_value_with_a_hash_is_still_replaced_whole(tmp_path):
    text = "  mirror: https://example.org/a#b\n  note: \"a#b\"   # пояснение\n"
    out = _set(tmp_path, text, ("mirror", "https://example.org/c"), ("note", '"c"'))
    assert out.splitlines()[0] == "  mirror: https://example.org/c", out
    assert out.splitlines()[1].startswith('  note: "c"'), out


def test_the_real_template_keeps_its_comments(tmp_path):
    root = Path(__file__).resolve().parents[3]
    text = (root / "conf" / "agent" / "network.yaml").read_text(encoding="utf-8")
    keys = ("server_host", "server_port", "server_name")
    comments = {k: next(ln.split("#", 1)[1] for ln in text.splitlines() if ln.strip().startswith(f"{k}:")) for k in keys}
    out = _set(tmp_path, text, ("server_host", '"203.0.113.5"'), ("server_port", "51820"), ("server_name", '"Сервер 2"'))
    for k in keys:
        line = next(ln for ln in out.splitlines() if ln.strip().startswith(f"{k}:"))
        assert line.endswith("#" + comments[k]), line
