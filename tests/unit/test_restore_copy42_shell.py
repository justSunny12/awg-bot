"""`awg-bot restore` копии выпуска 4.x: шаг схемы над её базой — до остановки службы.

Порядок в настоящей cmd_restore (bash, каталоги во временной папке, инструменты —
подставные функции с журналом вызовов, как в test_restore_safety): после расшифровки и
распаковки — сторож метки с базой копии; печать «step1» — перевод базы копии
`tools.restore_merge --migrate` в том же каталоге; дальше выпуск, план и слияние по
переведённой базе. Отказ сторожа (копия промежуточной сборки) или шага (ключ без
владельца) — до остановки службы, с причиной, живое не тронуто; без «step1» шага нет.

Цена ошибки: шаг после остановки — простой службы на отказе, который был виден заранее;
план по непереведённой базе — отказ слияния уже при остановленной службе.
"""
from __future__ import annotations

import json

import pytest

from tests.botscript import flat
from tests.conftest import tmp_env
from tests.unit.test_restore_safety import OLD, Host, prelude

pytestmark = pytest.mark.unit

CHECK_OK = "    tools.check_backup) return 0 ;;"
PLAN = '        --plan) echo "ПЛАН"; [[ "$3" == "--save" ]] && echo "{}" > "$4" ;;'
KEY = "zz_nobody_knows"


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


def _run(script, h: Host, *args: str, check: str = "    tools.check_backup) echo step1 ;;",
         migrate: str = "") -> object:
    import subprocess
    lines = prelude(script, h)
    lines[lines.index(CHECK_OK)] = check
    lines.insert(lines.index(PLAN), migrate or f'        --migrate) echo "migrated $2" >> "{h.log}" ;;')
    prog = "\n".join(lines + ['cmd_restore "$@"'])
    return subprocess.run(["bash", "-c", prog, "x", *args], capture_output=True, text=True, timeout=30,
                          env=tmp_env(h.tmp))


def _at(calls: list[str], head: str) -> int:
    return calls.index(next(x for x in calls if x.startswith(head)))


def test_a_copy_through_the_step_is_stepped_before_the_release_the_plan_and_the_stop(script, tmp_path):
    h = Host(tmp_path)
    r = _run(script, h, "--yes", str(h.src))
    assert r.returncode == 0, r.stderr
    c = h.calls()
    check = next(x for x in c if x.startswith("py tools.check_backup "))
    copy = check.split("--meta ", 1)[1].split(" ", 1)[0].rsplit("/state/", 1)[0]
    assert f"--db {copy}/state/bot.db" in check, check
    order = [_at(c, "py tools.check_backup"), _at(c, f"py tools.restore_merge --migrate {copy}"),
             _at(c, "py tools.restore_release"), _at(c, f"py tools.restore_merge --plan {copy}"),
             c.index("systemctl stop awg-bot"), _at(c, f"py tools.restore_merge --copy {copy}")]
    assert order == sorted(order), c
    assert f"migrated {copy}" in c


def test_without_the_mark_there_is_no_step(script, tmp_path):
    h = Host(tmp_path)
    r = _run(script, h, "--yes", str(h.src), check=CHECK_OK)
    assert r.returncode == 0, r.stderr
    assert not any(x.startswith("py tools.restore_merge --migrate") for x in h.calls())


def test_a_refused_step_stops_before_the_service_with_the_key_named(script, tmp_path):
    h = Host(tmp_path)
    r = _run(script, h, "--yes", str(h.src),
             migrate=f'        --migrate) echo "DUMMY {KEY}" >&2; return 1 ;;')
    assert r.returncode != 0 and KEY in r.stderr, r.stderr
    c = h.calls()
    assert "systemctl stop awg-bot" not in c and not any(x.startswith("py tools.restore_merge --plan") for x in c)
    assert not any(x.startswith("py tools.restore_release") for x in c)
    assert h.live() == OLD and h.leftovers() == []


def test_a_refused_step_of_a_copy_from_the_chat_tells_the_administrator(script, tmp_path):
    h = Host(tmp_path)
    pending = h.backups / "restore-pending.tgz.enc"
    pending.write_bytes(h.src.read_bytes())
    r = _run(script, h, "--yes", str(pending), migrate=f'        --migrate) echo "DUMMY {KEY}" >&2; return 1 ;;')
    assert r.returncode != 0
    marker = json.loads((h.data / "restore-failed.json").read_text(encoding="utf-8"))
    assert KEY in marker["failed"]
    c = h.calls()
    assert "systemctl restart awg-bot" in c and "systemctl stop awg-bot" not in c and not pending.exists()


def test_a_copy_of_a_build_is_refused_before_the_step_and_the_stop(script, tmp_path):
    h = Host(tmp_path)
    r = _run(script, h, "--yes", str(h.src), check='    tools.check_backup) echo "DUMMY-build" >&2; return 1 ;;')
    assert r.returncode != 0 and "DUMMY-build" in r.stderr, r.stderr
    c = h.calls()
    assert "systemctl stop awg-bot" not in c
    assert not any(x.startswith(("py tools.restore_merge", "py tools.restore_release")) for x in c)
    assert h.live() == OLD
