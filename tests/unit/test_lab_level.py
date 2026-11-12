"""Сторож состава уровня стенда: сценарий уровня существует файлом и не помечен черновиком,
черновик не запускается без перечня и не засчитывается пройденным.

Черновик — сценарий с строкой `# ЧЕРНОВИК: …` в шапке (`tests/lab/level.sh`); такой сценарий
пока ничего не проверяет и выходит нулём. Состав считают `run.sh` и `par.sh` через `level.sh`.

Цена ошибки: черновик, засчитанный пройденным, — «пройдено N» полного уровня перед предрелизной
сборкой, в которое входит проверка, которой нет: переезд по взглядам или ответ гостя считаются
проверенными на стенде, а на деле не запускались ни разу.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LAB = ROOT / "tests" / "lab"
SCEN = LAB / "scenarios"
# черновики стенда — закрытый перечень в обе стороны: доделанный снимает пометку и уходит отсюда
DRAFTS = frozenset({"s02_guest", "s03_move"})


def _level(scen: Path) -> tuple[list[str], list[str]]:
    """(сценарии уровня, черновики) — как их видит level.sh."""
    out = subprocess.run(
        ["bash", "-c", '. "$1"; lab_level "$2"; echo ---; lab_drafts "$2"', "level", str(LAB / "level.sh"), str(scen)],
        capture_output=True, text=True, timeout=30, check=True).stdout
    level, drafts = out.split("---\n")
    return level.split(), drafts.split()


def _scenario(path: Path, draft: bool, body: str = "echo ok") -> None:
    head = "#!/bin/bash\n# сценарий для проверки состава уровня\n"
    if draft:
        head += "# ЧЕРНОВИК: ещё ничего не проверяет\n"
    path.write_text(head + body + "\n", encoding="utf-8")


def test_every_level_scenario_exists_as_a_file_and_is_not_a_draft():
    level, drafts = _level(SCEN)
    files = sorted(p.stem for p in SCEN.glob("*.sh"))
    assert level, "уровень стенда пуст — level.sh не видит сценариев"
    missing = [n for n in level if not (SCEN / f"{n}.sh").is_file()]
    assert not missing, f"в уровне стенда сценарии без файла: {missing}"
    marked = [n for n in level if "# ЧЕРНОВИК:" in (SCEN / f"{n}.sh").read_text(encoding="utf-8")]
    assert not marked, f"в уровне стенда черновики: {marked}"
    assert sorted(level + drafts) == files, "каждый файл сценария — либо в уровне, либо черновик"


def test_the_drafts_are_exactly_the_known_ones():
    _, drafts = _level(SCEN)
    assert set(drafts) == DRAFTS, (
        f"черновики стенда {sorted(drafts)} при перечне {sorted(DRAFTS)}: доделанный сценарий снимает пометку "
        "и уходит из перечня, новый черновик — осознанно сюда и в README стенда")


def test_par_layout_without_names_holds_the_level_and_no_draft():
    """Раскладка par.sh без перечня (сухой прогон, ВМ не трогаются) — ровно сценарии уровня."""
    env = {**os.environ, "LAB_PAR_AWAKE": "1", "LAB_VMS": "vm-a vm-b", "LAB_PAR_DRY": "1"}
    res = subprocess.run(["bash", str(LAB / "par.sh")], capture_output=True, text=True, timeout=60, env=env)
    assert res.returncode == 0, res.stderr
    laid = [n for line in res.stdout.splitlines() if line.startswith("vm-") for n in line.split(":", 1)[1].split()]
    level, _ = _level(SCEN)
    assert sorted(laid) == sorted(level), f"par.sh разложил {sorted(laid)}, уровень — {sorted(level)}"
    other = [line for line in res.stdout.splitlines() if not line.startswith("vm-")]
    for name in DRAFTS:
        assert any(name in line for line in other), f"par.sh не назвал черновик {name} вне уровня: {res.stdout}"


def test_par_runs_a_draft_named_explicitly():
    env = {**os.environ, "LAB_PAR_AWAKE": "1", "LAB_VMS": "vm-a", "LAB_PAR_DRY": "1"}
    res = subprocess.run(["bash", str(LAB / "par.sh"), "s02_guest"], capture_output=True, text=True, timeout=60, env=env)
    assert res.returncode == 0 and "vm-a" in res.stdout and "s02_guest" in res.stdout, res.stdout + res.stderr


# ── самопроверка на подложенных сценариях ───────────────────────────────────

def test_level_sh_sees_a_planted_draft_and_only_the_header_marker(tmp_path):
    scen = tmp_path / "scenarios"
    scen.mkdir()
    _scenario(scen / "s01_real.sh", draft=False)
    _scenario(scen / "s02_draft.sh", draft=True, body="exit 0")
    # слово в теле или в другом регистре — не пометка: пометка — строка шапки целиком с начала
    _scenario(scen / "s03_mentions.sh", draft=False, body='# Черновик был, доделан\necho "# ЧЕРНОВИК: в выводе"')
    (scen / "notes.txt").write_text("# ЧЕРНОВИК: не сценарий\n", encoding="utf-8")
    level, drafts = _level(scen)
    assert level == ["s01_real", "s03_mentions"], level
    assert drafts == ["s02_draft"], drafts


def _run_copy(tmp_path: Path, *args: str) -> str:
    """run.sh в копии стенда: самопроверка зоны, топология и net.sh — заглушки, root — подставной `id`."""
    lab = tmp_path / "tests" / "lab"
    (lab / "scenarios").mkdir(parents=True)
    shutil.copy(LAB / "run.sh", lab / "run.sh")
    shutil.copy(LAB / "level.sh", lab / "level.sh")
    for stub in ("lab.sh", "net.sh"):
        (lab / stub).write_text("exit 0\n", encoding="utf-8")
    (tmp_path / "install").mkdir()
    (tmp_path / "install" / "reserve-zone-setup.sh").write_text("exit 0\n", encoding="utf-8")
    _scenario(lab / "scenarios" / "s01_real.sh", draft=False)
    _scenario(lab / "scenarios" / "s02_draft.sh", draft=True, body="exit 0")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "id").write_text('#!/bin/sh\n[ "$1" = -u ] && { echo 0; exit 0; }\nexec /usr/bin/id "$@"\n',
                             encoding="utf-8")
    (bin_ / "id").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    res = subprocess.run(["bash", str(lab / "run.sh"), "--no-suite", *args],
                         capture_output=True, text=True, timeout=60, env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


def test_run_skips_a_planted_draft_and_does_not_count_it(tmp_path):
    out = _run_copy(tmp_path)
    lines = out.splitlines()
    assert any(line.startswith("PASS s01_real") for line in lines), out
    assert not any(line.startswith("PASS s02_draft") for line in lines), f"черновик засчитан пройденным: {out}"
    assert any(line.startswith("SKIP s02_draft") for line in lines), f"о пропуске черновика ни строки: {out}"
    assert sum(line.startswith("PASS") for line in lines) == 1, out


def test_run_runs_a_planted_draft_named_in_only(tmp_path):
    out = _run_copy(tmp_path, "--only", "s02_draft")
    lines = out.splitlines()
    assert any(line.startswith("PASS s02_draft") for line in lines), out
    assert not any(line.startswith("PASS s01_real") for line in lines), out
