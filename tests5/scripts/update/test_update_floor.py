"""
`awg-bot update` и версия совместимости: поставка ниже COMPAT_FLOOR
установленного кода — отказ до остановки сервиса («откат ниже 3.4.0
невозможен: путь назад — awg-bot rollback…»); выше — как раньше. Минимума
обновления и проверки таймера файервола прежних выпусков у скрипта нет:
обновление скриптом идёт только между выпусками 5.x.

Прогоняется настоящая cmd_update из awg-bot.sh до остановки сервиса:
подставной systemctl на `stop` завершает прогон — дальше подмена кода,
которую проверяют другие тесты.
"""
from __future__ import annotations

import io
import subprocess
import tarfile

import pytest

from tests5.kit.shell import flat
from tests5.kit.shell import tmp_env

from tests5.scripts.update.test_cli_script import _extract_func

pytestmark = pytest.mark.unit

FUNCS = ("locate_tgz", "compat_floor", "tree_version", "version_lt", "update_first_exit",
         "update_work_drop", "parts_stop", "cmd_update")


def _release(path, version: str, floor: str = "") -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        files = [("awg-bot/awgbot/__main__.py", b""), ("awg-bot/awg-bot.sh", b"#!/bin/bash\n"),
                 ("awg-bot/awgbot/__version__.py", f'__version__ = "{version}"\n'.encode())]
        if floor:
            files.append(("awg-bot/awgbot/core/compat.py",
                          f'COMPAT_FLOOR = "{floor}"\nUPDATE_FROM = "{floor}"\n'.encode()))
        for name, raw in files:
            ti = tarfile.TarInfo(name); ti.size = len(raw); tar.addfile(ti, io.BytesIO(raw))
    path.write_bytes(buf.getvalue())


def _run(tmp_path, version: str, *, installed: str = "3.4.0", floor: str = "", timer: bool = False) \
        -> tuple[subprocess.CompletedProcess, list[str]]:
    """`timer` — таймер отката файервола прежней версии активен. Вопросы
    `systemctl is-active` в журнал вызовов не идут (они ничего не меняют) —
    они в файле `asked`."""
    tmp_path.mkdir(exist_ok=True)
    inst = tmp_path / "opt"; (inst / "awgbot" / "core").mkdir(parents=True)
    (inst / "awgbot" / "core" / "compat.py").write_text('COMPAT_FLOOR = "3.4.0"\n', encoding="utf-8")
    if installed:
        (inst / "awgbot" / "__version__.py").write_text(f'__version__ = "{installed}"\n', encoding="utf-8")
    tgz = tmp_path / "awg-bot.tgz"
    _release(tgz, version, floor)
    log = tmp_path / "calls"
    script = flat()
    prog = "\n".join([
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path}/data"; SERVICE=awg-bot; AGENT_SERVICE=awg-agent; AWG_UPDATE_KEEP=1',
        f'SELF_DIR="{tmp_path}"',
        'log() { echo "LOG $*"; }; die() { echo "DIE $*" >&2; exit 1; }; warn() { echo "WARN $*" >&2; }',
        "require_root() { :; }; require_installed() { :; }; ensure_python() { :; }; chown() { :; }",
        "update_lock() { :; }; update_mark_clear() { :; }; jobs_probe() { :; }",
        "prev_return_exec_put() { :; }; prev_return_head_put() { :; }",   # план возврата — до останова: его проверяют другие тесты
        f'systemctl() {{ if [[ "$1" == is-active ]]; then echo "$*" >> "{tmp_path}/asked"; '
        f'[[ {"1" if timer else "0"} == 1 && "$3" == awg-bot-fw-rollback.timer ]]; return; fi; '
        f'echo "systemctl $*" >> "{log}"; [[ "$1" == stop ]] && exit 0; }}',
        *(_extract_func(script, f) for f in FUNCS),
        f'cmd_update "{tgz}"',
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env=tmp_env(tmp_path))
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, calls


def test_an_archive_below_the_floor_is_refused_before_the_service_stops(tmp_path):
    r, calls = _run(tmp_path, "3.3.1")
    assert r.returncode == 1 and ("откат ниже 3.4.0 невозможен: путь назад — awg-bot rollback, а снимка данных прежней версии здесь нет "
                                  "— остаётся чистая установка") in r.stderr, r.stderr
    assert calls == [], "сервис тронут до отказа"


def test_an_archive_above_the_floor_goes_on_as_before(tmp_path):
    r, calls = _run(tmp_path, "3.4.1")
    assert r.returncode == 0, r.stderr
    assert calls == ["systemctl stop awg-bot"]


def test_a_hotfix_of_the_floor_is_not_below_it(tmp_path):
    r, calls = _run(tmp_path, "3.4.0.2")
    assert r.returncode == 0 and calls == ["systemctl stop awg-bot"], r.stderr


# ── снятое: прежних выпусков скрипт не знает ─────────────────────────────────

def test_no_old_timer_is_asked_and_no_minimum_is_read(tmp_path):
    r, calls = _run(tmp_path, "4.1.0", installed="3.4.0", floor="4.0.0")
    assert r.returncode == 0 and calls == ["systemctl stop awg-bot"], r.stderr
    asked = (tmp_path / "asked").read_text(encoding="utf-8").split() if (tmp_path / "asked").exists() else []
    assert "awg-bot-fw-rollback.timer" not in asked
    body = _extract_func(flat(), "cmd_update")
    assert "UPDATE_FROM" not in body and "fw-rollback" not in body
