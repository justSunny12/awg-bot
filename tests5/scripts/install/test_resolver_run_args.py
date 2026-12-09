"""awg-resolver-setup.sh исполняет команды по аргументам, без eval.

Скрипт работает от root; пути и имя службы приходят из окружения вызывающего.
Пока `run` отдавал строку `eval`, путь с кавычкой или `$(…)` становился командой.
Теперь программа получает аргументы как есть, а план печатает команды прежними
строками — с кавычками и перенаправлениями, как их прочтёт человек (эталоны
вызовов — tests/unit/test_shsnap.py).

Скрипт гоняется целиком обвязкой эталонов (tests5/kit/shkit.py): подставные программы,
временный корень хоста.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests5.kit.shcases.resolver import BASE, CONF, DIG, UNITS, conf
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
    calls = re.findall(r"(?<![\w-])run +(\S+)", re.sub(r"#.*", "", script))
    assert calls == ["systemctl"] * 3, calls


def _commands(stdout: list[str]) -> list[str]:
    """Строки плана с командами (записи файлов план называет словами — их здесь нет)."""
    return [ln[len("  would: "):] for ln in stdout if re.match(r"  would: [A-Za-z]", ln)]


def test_the_plan_prints_every_command_as_before_and_runs_nothing(tmp_path):
    """Все ветки плана, что прежде шли строкой через run: правки конфига обвязки (три
    выражения sed), пакет и отметка «ставили мы», перезапуск службы."""
    base = "bind-interfaces\ncache-size=10000\nlisten-address=10.8.1.1\n"
    snap = run_case(Case(S, "plan-all", ("plan", "10.8.1.1"), seed={BASE: base}), tmp_path)
    assert snap["rc"] == 0, snap
    b = f"<R>{BASE}"
    assert _commands(snap["stdout"]) == [
        f"sed -i '/^bind-interfaces$/d' '{b}'",
        f"sed -i '/^cache-size=/d' '{b}'",
        f"sed -i '/^listen-address=10\\.8\\.1\\.1$/d' '{b}'",
        "DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq >/dev/null",
        "mkdir -p '<R>/etc/awg-bot' && touch '<R>/etc/awg-bot/dnsmasq.installed'",
        "systemctl daemon-reload",
        "systemctl enable --now dnsmasq >/dev/null 2>&1 || true",
        "systemctl restart dnsmasq",
    ]
    assert [c["cmd"] for c in snap["calls"]] == ["mktemp", "systemctl list-unit-files"], snap["calls"]
    assert snap["tree"][b]["text"] == "seed", "план тронул конфиг обвязки"


def test_the_address_expression_removes_only_its_own_line(tmp_path):
    """Точки адреса в выражении sed экранированы: соседний адрес с тем же началом и
    строка, где вместо точек другие знаки, остаются."""
    base = "listen-address=10.8.1.1\nlisten-address=10.8.1.10\nlisten-address=10x8x1x1\n"
    snap = run_case(Case(S, "adopt", ("install", "10.8.1.1"), seed={BASE: base}, rules=(UNITS, DIG)), tmp_path)
    assert snap["rc"] == 0, snap
    assert snap["tree"][f"<R>{BASE}"]["text"] == ["listen-address=10.8.1.10", "listen-address=10x8x1x1", ""]


def test_paths_from_the_environment_reach_the_programs_as_is(tmp_path):
    """Кавычка, пробел и `$(…)` в путях из окружения — часть имени файла: ничего не
    исполнено, отметка пакета и правка конфига обвязки легли по этим путям."""
    mark = "<R>/etc/awg-bot/it's $(touch pwn).mark"
    base = "<R>/etc/dnsmasq.d/it's base;touch pwn2"
    snap = run_case(Case(S, "odd-paths", ("install", "10.8.1.1"),
                         env={"DNSMASQ_MARK": mark, "ROUTING_BASE_CONF": base},
                         seed={base[len("<R>"):]: "bind-interfaces\nlisten-address=10.255.53.1\n"},
                         rules=(DIG,)), tmp_path)
    assert snap["rc"] == 0, snap
    tree = snap["tree"]
    assert not [k for k in tree if k.endswith(("/pwn", "/pwn2"))], sorted(tree)
    assert mark in tree, sorted(tree)
    assert tree[base]["text"] == ["listen-address=10.255.53.1", ""]


def test_the_dropin_reload_is_a_command_by_arguments(tmp_path):
    """Режим dropin: изменившийся override — daemon-reload по аргументам, плана нет."""
    snap = run_case(Case(S, "dropin-reload", ("dropin",), seed={CONF: conf("10.8.1.1")}), tmp_path)
    assert snap["rc"] == 0, snap
    assert [c["cmd"] for c in snap["calls"]][-1] == "systemctl daemon-reload", snap["calls"]
