"""awg-resolver-setup.sh исполняет команды по аргументам, без eval.

Скрипт работает от root; пути и имя службы приходят из окружения вызывающего.
Пока `run` отдавал строку `eval`, путь с кавычкой или `$(…)` становился командой.
Теперь программа получает аргументы как есть, а план печатает команды прежними
строками — с кавычками и перенаправлениями, как их прочтёт человек.

Скрипт гоняется целиком обвязкой эталонов (tests5/kit/shkit.py): подставные программы,
временный корень хоста.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests5.kit.shcases.resolver import UP
from tests5.kit.shkit import Case, run_case

pytestmark = pytest.mark.unit

S = "awg-resolver-setup.sh"
SCRIPT = Path(__file__).resolve().parents[3] / "install" / S


@pytest.fixture(scope="module")
def script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def test_run_hands_no_string_to_eval_and_every_call_names_a_program(script):
    body = re.search(r"^run\(\) +\{.*$", script, re.M)
    assert body and '"$@"' in body.group(0) and "eval" not in body.group(0), body
    assert "eval" not in re.sub(r"#.*", "", script), "eval в коде скрипта"
    assert not re.search(r"""(?<![\w-])run +["']""", script), "команда строкой"
    # перезапуск своего юнита (оба вызова run) живёт в части скрипта install/lib/dnsport.sh
    part = (SCRIPT.parent / "lib" / "dnsport.sh").read_text(encoding="utf-8")
    calls = re.findall(r"(?<![\w-])run +(\S+)", re.sub(r"#.*", "", script + "\n" + part))
    assert calls == ["systemctl"] * 2, calls


def _commands(stdout: list[str]) -> list[str]:
    """Строки плана с командами (записи файлов план называет словами — их здесь нет)."""
    return [ln[len("  would: "):] for ln in stdout if re.match(r"  would: [A-Za-z]", ln)]


def test_the_plan_prints_every_command_and_runs_nothing(tmp_path):
    """Все ветки плана: пакет программы, перезапуск своего юнита."""
    snap = run_case(Case(S, "plan-all", ("plan", "10.8.1.1"), absent=("dnsmasq",)), tmp_path)
    assert snap["rc"] == 0, snap
    assert _commands(snap["stdout"]) == [
        "DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq-base >/dev/null",
        "systemctl daemon-reload",
        "systemctl enable awgbot-dns >/dev/null 2>&1 || true",
        "systemctl restart awgbot-dns",
    ]
    # порт план читает (держатель и его снос — строкой плана), но ничего не меняет
    assert [c["cmd"] for c in snap["calls"]] == ["mktemp"] * 3 + [
        "systemctl show -p MainPID --value awgbot-dns", "ss -Hlnup 'sport = :53'"], snap["calls"]


def test_paths_from_the_environment_reach_the_programs_as_is(tmp_path):
    """Кавычка, пробел и `$(…)` в путях из окружения — часть имени файла: ничего не
    исполнено, свои файлы легли по этим путям."""
    folder = "<R>/etc/it's $(touch pwn)"
    unit = "<R>/etc/systemd/system/x;touch pwn2.service"
    snap = run_case(Case(S, "odd-paths", ("install", "10.8.1.1"),
                         env={"RESOLVER_DIR": folder, "UNIT_FILE": unit}, rules=UP), tmp_path)
    assert snap["rc"] == 0, snap
    tree = snap["tree"]
    assert not [k for k in tree if k.endswith(("/pwn", "/pwn2"))], sorted(tree)
    assert f"{folder}/dnsmasq.conf" in tree and unit in tree, sorted(tree)
    assert f"{folder}/conf.d/awgbot-resolver.conf" in tree, sorted(tree)
