"""Маркер отказа восстановления (`restore-failed.json`) несёт код причины рядом со словами:
у каждого отказа сценария (`restore_die` в install/lib/restore.sh) — свой код из закрытого
перечня договора (`model.RestoreCode`), перечень и сценарий сверены в обе стороны; голый
отказ — `aborted`; следующий старт отдаёт код операцией `restore_done`, слова — прежние;
маркер прежнего вида (без кода) читается как прежде.

Цена ошибки: отказ без кода или с кодом вне перечня — клиент договора показывает
«неизвестная причина», хотя слова сценария её называют; код, оставшийся от прежнего
отказа, — человеку называют не ту причину.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import get_args

import pytest

from awgbot.agent.backups import _contract, _restore
from awgbot.agent.backups import model as bm
from awgbot.domain.services.agentports_backups import Files
from tests.botscript import flat
from tests.unit.test_cli_script import _extract_func
from tests.unit.test_restore_safety import Host, run

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
RESTORE_SH = ROOT / "install" / "lib" / "restore.sh"
_DIE = re.compile(r'\brestore_die\s+(".*")\s*([a-z_]*)\s*(?:;|\}|$)')
_SET = re.compile(r"\bRESTORE_FAIL_CODE=([a-z_]+)\b")


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


def _sites() -> tuple[list[tuple[int, str]], set[str]]:
    """(номер строки, код) у каждого вызова restore_die; коды, поставленные присваиванием."""
    calls, assigned = [], set()
    for n, line in enumerate(RESTORE_SH.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith("#") or "restore_die()" in line:
            continue
        m = _DIE.search(line)
        if m:
            calls.append((n, m.group(2)))
        assigned |= set(_SET.findall(line))
    return calls, assigned


def test_every_refusal_of_the_script_names_a_code_of_the_contract_and_every_code_has_its_place():
    calls, assigned = _sites()
    named = {code for _, code in calls if code} | assigned
    assert len(calls) >= 25, calls
    assert named | {""} == set(get_args(bm.RestoreCode)), sorted(named ^ (set(get_args(bm.RestoreCode)) - {""}))
    lines = RESTORE_SH.read_text(encoding="utf-8").splitlines()
    for n, code in calls:
        if not code:                                   # причина уже поставлена — код рядом с ней
            near = "\n".join(lines[max(0, n - 12):n])
            assert _SET.search(near), f"restore.sh:{n}: отказ без кода и без кода рядом"


@pytest.mark.parametrize("kw, code", [
    ({"merge_fails": True}, "merge"),
    ({"stage_fails": True}, "prepare"),
    ({"mv_fail_at": 3}, "swap"),
    ({"blocks_fail": True}, "blocks"),
    ({"stays_active": True}, "stop"),
])
def test_the_marker_carries_the_code_of_the_place_and_the_same_words(script, tmp_path, kw, code):
    h = Host(tmp_path)
    r = run(script, h, "--yes", str(h.src), **kw)
    assert r.returncode != 0
    marker = json.loads((h.data / _restore.RESTORE_FAILED).read_text(encoding="utf-8"))
    assert marker["code"] == code and marker["failed"] and marker["failed"] in r.stderr, (marker, r.stderr)
    got = _contract.restore_done(_restore.failed_pop(Files(), h.data), None)
    assert got is not None and got.code == code and got.failed.detail == marker["failed"]


def test_an_open_archive_from_the_chat_is_coded_open(script, tmp_path):
    h = Host(tmp_path)
    pending = h.backups / "restore-pending.tgz.enc"
    pending.write_bytes(h.plain.read_bytes())          # не зашифрован — отказ до остановки
    assert run(script, h, "--yes", str(pending)).returncode != 0
    assert json.loads((h.data / _restore.RESTORE_FAILED).read_text(encoding="utf-8"))["code"] == "open"


def test_a_bare_failure_is_coded_aborted_and_a_stale_code_does_not_stay(script, tmp_path):
    h = Host(tmp_path)
    funcs = "\n".join(_extract_func(script, f) for f in ("json_str", "restore_die", "restore_fail_marker",
                                                         "restore_exit"))
    stubs = "\n".join(f"{n}() {{ :; }}" for n in ("restore_unstage", "restore_code_back", "restore_kernel_back",
                                                  "restore_prune_mark", "systemctl"))
    prog = (f'DATA_DIR="{h.data}"; RESTORE_YES=1; RESTORE_FAIL=""; RESTORE_PHASE=stopped\n'
            'RESTORE_TMP=""; RESTORE_PENDING=""; RESTORE_PLAN_FILE=""\n'
            'die() { exit 1; }\n'
            f"{funcs}\n{stubs}\ntrap restore_exit EXIT\nfalse\nexit 1\n")
    subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10)
    marker = json.loads((h.data / _restore.RESTORE_FAILED).read_text(encoding="utf-8"))
    assert marker["code"] == "aborted"


@pytest.mark.parametrize("call, code", [
    ('RESTORE_FAIL="DUMMY"; RESTORE_FAIL_CODE=release_script; restore_die "$RESTORE_FAIL"', "release_script"),
    ('RESTORE_FAIL_CODE=release_env; restore_die "DUMMY" merge', "merge"),
])
def test_a_refusal_without_its_own_code_keeps_the_one_set_with_its_reason(script, tmp_path, call, code):
    h = Host(tmp_path)
    funcs = "\n".join(_extract_func(script, f) for f in ("json_str", "restore_die", "restore_fail_marker"))
    prog = (f'set -euo pipefail\nDATA_DIR="{h.data}"; RESTORE_YES=1; RESTORE_FAIL=""\n'
            'die() { restore_fail_marker; exit 1; }\n'
            f"{funcs}\n{call}\n")
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10)
    assert r.returncode == 1, r.stderr
    marker = json.loads((h.data / _restore.RESTORE_FAILED).read_text(encoding="utf-8"))
    assert marker == {"failed": "DUMMY", "code": code, "release": "", "from": ""}


def test_a_marker_of_the_former_kind_reads_as_before(tmp_path):
    (tmp_path / _restore.RESTORE_FAILED).write_text('{"failed": "DUMMY", "release": "4.9.1", "from": "4.9.0"}',
                                                    encoding="utf-8")
    got = _contract.restore_done(_restore.failed_pop(Files(), tmp_path), None)
    assert got == bm.RestoreDone(failed=bm.RestoreFailed(detail="DUMMY", release="4.9.1", installed="4.9.0"),
                                 done=None)
