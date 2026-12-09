"""Адрес сервера для пользователей при свежей установке (awg-bot.sh `configure_topology_auto`, `host_ask`).

С терминалом установка спрашивает адрес одной строкой: Enter — определённый внешний IP, ввод — IP или доменное
имя; не по форме настройки (`tools/host_word.py` настоящий, через `bot_tool`) — вопрос снова с причиной. Без
терминала — определённый IP без вопроса. Адрес уже записан (установка поверх прежних настроек) — остаётся, вопроса
нет; записан не по форме (IPv6, правка руками) — с терминалом вопрос с определённым IP по Enter, без терминала или
без исполнимой проверки — остаётся, как прежде.

Функции скрипта настоящие; определение адреса (`ip`, `curl`), терминал (`tty_here`) и сам вопрос (`ask`) —
подставные: вопрос пишет в журнал имя переменной и умолчание и отвечает следующей строкой из заранее заданных.

Цена ошибки: за NAT определённый адрес чужой, а клиенты за сменой IP за именем не следуют — без вопроса человеку,
который работает по имени, выдаются конфигурации по IP; принятый не по форме адрес уходит в каждую ссылку; вопрос
без терминала обрывает установку; вопрос поверх прежних настроек перезаписывает адрес, по которому уже выданы
конфигурации; записанный не по форме адрес без вопроса агент отвергает, и конфигурации остаются без адреса.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests5.kit.shell import etc_globals, flat, sh_func

pytestmark = pytest.mark.unit

SRC = flat()
ROOT = Path(__file__).resolve().parents[3]
REAL = ("part_owner", "part_run", "part_read", "yaml_get", "yaml_set", "bot_tool", "host_ask",
        "configure_topology_auto")
DETECTED = "203.0.113.7"
NAME = "vpn.example.org"


def _install_dir(tmp_path: Path, *, venv: bool = True) -> Path:
    """Каталог установки: код этого дерева и интерпретатор прогона — `bot_tool` зовёт проверку как на хосте."""
    inst = tmp_path / "opt"
    inst.mkdir()
    for part in ("awgbot", "tools"):
        (inst / part).symlink_to(ROOT / part)
    if venv:
        (inst / "venv" / "bin").mkdir(parents=True)
        (inst / "venv" / "bin" / "python").symlink_to(sys.executable)
    return inst


def _run(tmp_path: Path, *, answers: tuple[str, ...] = (), tty: bool = True, before: str = "",
         venv: bool = True, real_tty: bool = False) -> tuple[subprocess.CompletedProcess, list[str], str]:
    """`answers` — ответы на вопросы по порядку (пусто — Enter); `before` — адрес в настройках до установки;
    `real_tty` — настоящие `tty_here` и `ask` в новой сессии без терминала. Возвращает (прогон, журнал, адрес)."""
    etc = tmp_path / "etc"
    (etc / "agent").mkdir(parents=True)
    app = etc / "agent" / "network.yaml"
    app.write_text(f"network:\n  server_host: \"{before}\"\n  server_name:\n", encoding="utf-8")
    inst = _install_dir(tmp_path, venv=venv)
    log = tmp_path / "said.log"
    ans = tmp_path / "answers"
    ans.write_text("".join(a + "\n" for a in answers), encoding="utf-8")
    stubs = [
        f'die() {{ echo "DIE $*" >> "{log}"; exit 1; }}; ok() {{ :; }}; log() {{ :; }}',
        f'warn() {{ echo "WARN $*" >> "{log}"; }}',
        f'configure_topology() {{ echo WIZARD >> "{log}"; }}',
        f'ip() {{ echo "1.1.1.1 via 203.0.113.1 dev eth0 src {DETECTED} uid 0"; }}',
        f'curl() {{ echo {DETECTED}; }}',
    ]
    if real_tty:
        stubs += [sh_func(SRC, "tty_here"), sh_func(SRC, "ask")]
    else:
        stubs += [
            f'tty_here() {{ return {0 if tty else 1}; }}',
            # Шестой вопрос — значит, повтор не кончается: обрыв вместо зависания прогона
            f'ask() {{ echo "ASK $1 [$3]" >> "{log}"; n=$((${{n:-0}} + 1)); [[ $n -le 5 ]] || exit 3; '
            'local v=""; IFS= read -r v <&7 || v=""; printf -v "$1" "%s" "${v:-$3}"; }',
        ]
    prog = "\n".join([
        "set -euo pipefail", f'exec 7<"{ans}"', etc_globals(tmp_path, etc=etc),
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"; AGENT_USER=nobody-DUMMY; BOT_USER=nobody-DUMMY',
        *stubs, *(sh_func(SRC, n) for n in REAL), "configure_topology_auto"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60,
                       env={"PATH": "/usr/bin:/bin"}, stdin=subprocess.DEVNULL, start_new_session=real_tty)
    said = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    host = next(ln for ln in app.read_text(encoding="utf-8").splitlines() if "server_host:" in ln)
    return r, said, host.split(":", 1)[1].strip().strip('"')


def _asked(said: list[str]) -> list[str]:
    return [s for s in said if s.startswith("ASK ")]


def test_enter_takes_the_detected_address(tmp_path):
    r, said, host = _run(tmp_path, answers=("",))
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert _asked(said) == [f"ASK _ha_a [{DETECTED}]"], said
    assert host == DETECTED


def test_a_name_goes_to_the_setting(tmp_path):
    r, said, host = _run(tmp_path, answers=(NAME,))
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert len(_asked(said)) == 1 and host == NAME, said
    assert not [s for s in said if s.startswith("WARN")], said


def test_a_word_out_of_form_is_asked_again_with_its_reason(tmp_path):
    r, said, host = _run(tmp_path, answers=("10.8.1.300", "bad_name!", NAME))
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert len(_asked(said)) == 3, said
    warned = [s for s in said if s.startswith("WARN")]
    assert len(warned) == 2 and warned[0] != warned[1], "причина отказа — не своя у каждого ответа"
    assert host == NAME


def test_without_a_terminal_the_detected_address_is_written_without_a_question(tmp_path):
    r, said, host = _run(tmp_path, answers=(NAME,), tty=False)
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert _asked(said) == [] and host == DETECTED, said


def test_without_a_terminal_the_real_question_is_not_reached(tmp_path):
    """Настоящие `tty_here` и `ask` в сессии без терминала: установка не обрывается отказом вопроса."""
    probe = subprocess.run(["bash", "-c", ": </dev/tty && echo open"], capture_output=True, text=True,
                           timeout=30, stdin=subprocess.DEVNULL, start_new_session=True)
    if "open" in probe.stdout:
        pytest.skip("в этой среде /dev/tty открывается и без терминала")
    r, said, host = _run(tmp_path, real_tty=True)
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert not [s for s in said if s.startswith("DIE")] and host == DETECTED, said


@pytest.mark.parametrize("before", [NAME, "198.51.100.4"])
def test_an_address_kept_from_the_former_install_stays_without_a_question(tmp_path, before):
    r, said, host = _run(tmp_path, answers=("",), before=before)
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert _asked(said) == [] and host == before, said


def test_an_unrunnable_check_takes_the_answer_as_typed_with_a_warning(tmp_path):
    r, said, host = _run(tmp_path, answers=(NAME,), venv=False)
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert len(_asked(said)) == 1 and host == NAME, said
    assert len([s for s in said if s.startswith("WARN")]) == 1, said


def test_the_check_is_the_tool_of_the_setting():
    body = sh_func(SRC, "host_ask")
    assert "bot_tool tools.host_word" in body, body
    assert os.path.exists(ROOT / "tools" / "host_word.py")


@pytest.mark.parametrize("before", ["2001:db8::1", "10.8.1.300"])
def test_a_kept_address_out_of_form_is_asked_again_with_the_detected_one(tmp_path, before):
    r, said, host = _run(tmp_path, answers=("",), before=before)
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert _asked(said) == [f"ASK _ha_a [{DETECTED}]"] and host == DETECTED, said
    assert len([s for s in said if s.startswith("WARN")]) == 1, said


def test_without_a_terminal_a_kept_address_out_of_form_stays(tmp_path):
    r, said, host = _run(tmp_path, answers=(NAME,), before="2001:db8::1", tty=False)
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert _asked(said) == [] and host == "2001:db8::1", said


def test_without_the_check_a_kept_address_stays(tmp_path):
    r, said, host = _run(tmp_path, answers=(NAME,), before="2001:db8::1", venv=False)
    assert r.returncode == 0, r.stdout + r.stderr + str(said)
    assert _asked(said) == [] and host == "2001:db8::1", said
