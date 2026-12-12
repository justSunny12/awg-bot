"""Вторая половина обновления освежает шаблон юнита линков сервера (install/lib/updpost.sh, link_unit_refresh).

Свойства: на сервере шаблон прежнего вида (без порядка с агентом) переписывается скриптом линка поставки и юниты
перечитываются, экземпляры линков не перезапускаются; повтор — ничего; шаблона нет — скрипт не зовётся; на шлюзе
шаг ничего не делает; отказ скрипта — предупреждение с последней строкой его вывода и командой повтора, обновление
идёт дальше; шаг стоит в cmd_post_update после
шагов окружения (копия скрипта в /usr/local/sbin уже новая) и до запуска частей.

Цена ошибки: стоящие серверы остаются при шаблоне без порядка — при их перезагрузке шлюзы держат мёртвую сессию
до keepalive ядра, десятки минут.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_value, fake_cmd, flat, put_core_env, sh_func

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
BEFORE = f"Before={Path(core_value('AGENT_UNIT_PATH')).name}"
OLD = ("[Unit]\nDescription=DUMMY\nAfter=network-online.target\n\n[Service]\nType=oneshot\n"
       "ExecStart=/usr/local/sbin/routing-link-setup.sh --reassert\n"
       "ExecStop=/usr/local/sbin/routing-link-setup.sh --down\n")


class _Host:
    def __init__(self, tmp: Path, role: str = "server", script: Path | None = None):
        self.tmp = tmp
        self.etc = tmp / "etc"
        put_core_env(self.etc, role)
        self.unit = tmp / "awg-link@.service"
        self.log = tmp / "calls.log"
        self.bin = tmp / "bin"; self.bin.mkdir()
        fake_cmd(self.bin / "id", "echo 0\n")
        for name in ("systemctl", "install", "mkdir", "awg-quick", "ip", "awg"):
            fake_cmd(self.bin / name, f'echo "{name} $*" >> {self.log}\nexit 0\n')
        self.inst = ROOT
        if script is not None:
            self.inst = tmp / "inst"; (self.inst / "install").mkdir(parents=True)
            (self.inst / "install" / "routing-link-setup.sh").write_text(script.read_text(encoding="utf-8"), encoding="utf-8")

    def run(self) -> subprocess.CompletedProcess:
        self.log.write_text("", encoding="utf-8")
        src = flat()
        prog = "\n".join([
            "set -euo pipefail",
            f'INSTALL_DIR="{self.inst}"; ETC_DIR="{self.etc}"; CORE_ENV="$ETC_DIR/core/core.env"',
            f'LINK_UNIT_TEMPLATE="{self.unit}"',
            'warn() { echo "WARN $*"; }; ok() { echo "OK $*"; }',
            *(sh_func(src, n) for n in ("core_get", "install_role", "is_gateway_role", "link_unit_refresh")),
            'link_unit_refresh; echo "rc=$?"',
        ])
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                              env={"PATH": f"{self.bin}:/usr/bin:/bin"})

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()


def test_a_server_template_of_the_former_form_is_rewritten_and_reloaded(tmp_path):
    host = _Host(tmp_path)
    host.unit.write_text(OLD, encoding="utf-8")
    r = host.run()
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "rc=0", r.stdout + r.stderr
    assert BEFORE in host.unit.read_text(encoding="utf-8").splitlines()
    c = host.calls()
    assert "systemctl daemon-reload" in c, c
    assert not [x for x in c if x.startswith("systemctl ") and x != "systemctl daemon-reload"], c
    assert not [x for x in c if x.startswith(("awg-quick", "ip ", "awg "))], c
    assert any(x.startswith("OK ") for x in r.stdout.splitlines()), r.stdout


def test_a_second_run_changes_nothing(tmp_path):
    host = _Host(tmp_path)
    host.unit.write_text(OLD, encoding="utf-8")
    assert host.run().returncode == 0
    was = host.unit.read_text(encoding="utf-8")
    r = host.run()
    assert r.returncode == 0 and r.stdout.splitlines() == ["rc=0"], r.stdout + r.stderr
    assert host.unit.read_text(encoding="utf-8") == was and host.calls() == []


def test_no_template_no_call(tmp_path):
    spy = tmp_path / "spy.sh"
    spy.write_text(f'#!/bin/sh\necho "link $*" >> {tmp_path / "calls.log"}\n', encoding="utf-8")
    host = _Host(tmp_path, script=spy)
    r = host.run()
    assert r.returncode == 0 and r.stdout.splitlines() == ["rc=0"], r.stdout + r.stderr
    assert host.calls() == [] and not host.unit.exists()


def test_the_gateway_does_not_take_the_step(tmp_path):
    spy = tmp_path / "spy.sh"
    spy.write_text(f'#!/bin/sh\necho "link $*" >> {tmp_path / "calls.log"}\n', encoding="utf-8")
    host = _Host(tmp_path, role="gateway", script=spy)
    host.unit.write_text(OLD, encoding="utf-8")
    r = host.run()
    assert r.returncode == 0 and r.stdout.splitlines() == ["rc=0"], r.stdout + r.stderr
    assert host.calls() == [] and host.unit.read_text(encoding="utf-8") == OLD


def test_a_failed_script_warns_and_the_update_goes_on(tmp_path):
    bad = tmp_path / "bad.sh"
    bad.write_text("#!/bin/sh\necho first\necho 'DUMMY: last'\nexit 1\n", encoding="utf-8")
    host = _Host(tmp_path, script=bad)
    host.unit.write_text(OLD, encoding="utf-8")
    r = host.run()
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "rc=0", r.stdout + r.stderr
    warns = [x for x in r.stdout.splitlines() if x.startswith("WARN ")]
    assert len(warns) == 1, r.stdout
    assert "DUMMY: last" in warns[0] and "first" not in warns[0], "в предупреждении — последняя строка скрипта"
    assert f"sh {host.inst}/install/routing-link-setup.sh --unit" in warns[0], "нет команды повтора"


def test_the_step_runs_after_the_environment_steps_and_before_the_parts_start():
    body = sh_func(flat(), "cmd_post_update")
    lines = [ln.strip() for ln in body.splitlines()]
    assert re.search(r"^\s*link_unit_refresh\s*$", body, re.M), "шаг не зовётся во второй половине"
    at = lines.index("link_unit_refresh")
    assert lines.index("update_env_steps") < at < next(i for i, ln in enumerate(lines) if ln.startswith("parts_start"))
