"""Минимум выпуска (`requires`) внутри линии не понижается: инструмент выпуска и сборка отказывают.

Хост сверяет минимум только самой цели. Выпуск с минимумом ниже, чем у предыдущего, провёл бы хост мимо ступени,
которую предыдущий назвал обязательной. Предыдущий выпуск или его минимум не узнать — тоже отказ: молчание здесь
читалось бы как «предыдущего нет». Дерево выпуска — маленькое, во временном каталоге; инструмент — настоящий.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.agent.updates.github import meta as m
from tests5.kit.shell import sh_func

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
LINE = "5.0.0"
COPIED = ("tools/__init__.py", "tools/release_meta.py", "awgbot/agent/updates/github/meta.py", "install/awg.lock")


def _doc(version: str, requires: str) -> str:
    gen = next(int(x.split("=")[1]) for x in (ROOT / "install" / "awg.lock").read_text(encoding="utf-8").splitlines()
               if x.startswith("AWG_GENERATION="))
    return json.dumps({"schema": m.SCHEMA, "version": version, "awg_gen": gen, "compat_floor": LINE,
                       "requires": requires})


def _tree(tmp_path: Path, version: str, *, journal: tuple[str, ...] | None, files: dict[str, str]) -> Path:
    """Дерево выпуска `version` линии `LINE`: записи журнала (`None` — журнала нет) и минимумы готовых файлов."""
    root = tmp_path / "src"
    for name in COPIED:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, root / name)
    (root / "awgbot" / "core").mkdir(parents=True)
    (root / "awgbot" / "core" / "compat.py").write_text(f'COMPAT_FLOOR = "{LINE}"\n', encoding="utf-8")
    (root / "awgbot" / "__version__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    (root / "docs" / "releases").mkdir(parents=True)
    if journal is not None:
        body = "# DUMMY\n\n" + "".join(f"## v{v} — DUMMY\n\nDUMMY\n\n" for v in journal)
        (root / "docs" / "CHANGELOG.md").write_text(body, encoding="utf-8")
    for v, requires in files.items():
        (root / "docs" / "releases" / f"v{v}.json").write_text(_doc(v, requires), encoding="utf-8")
    return root


def _env() -> dict[str, str]:
    # разбор берёт словарь причин из пакета — его даёт настоящее дерево; сам инструмент и его данные — из временного
    return {**os.environ, "PYTHONPATH": str(ROOT), "PYTHON": sys.executable}


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "tools.release_meta", *args], cwd=root, capture_output=True, text=True,
                          timeout=60, env=_env())


def _refused(r: subprocess.CompletedProcess[str], *names: str) -> None:
    assert r.returncode == 1 and r.stdout == "", r.stdout + r.stderr
    assert "Traceback" not in r.stderr and all(n in r.stderr for n in names), r.stderr


def test_a_minimum_below_the_previous_release_is_not_written(tmp_path):
    root = _tree(tmp_path, "5.0.3", journal=("5.0.2", "5.0.0", "4.2.0"), files={"5.0.0": "5.0.0", "5.0.2": "5.0.1"})
    _refused(_run(root, "--write"), "5.0.0", "v5.0.2", "5.0.1")
    assert not (root / "docs" / "releases" / "v5.0.3.json").exists(), "файл записан вопреки отказу"
    _refused(_run(root))


@pytest.mark.parametrize("was", ["5.0.0", "5.0.0.0"])
def test_the_same_minimum_is_written(tmp_path, was):
    root = _tree(tmp_path, "5.0.3", journal=("5.0.2", "5.0.0"), files={"5.0.0": "5.0.0", "5.0.2": was})
    r = _run(root, "--write")
    assert r.returncode == 0, r.stderr
    assert json.loads((root / "docs" / "releases" / "v5.0.3.json").read_text(encoding="utf-8"))["requires"] == LINE


@pytest.mark.parametrize(("requires", "ok"), [("5.0.1", False), ("5.0.2", True), ("5.0.10", True)])
def test_the_check_of_the_build_compares_the_minimum_by_numbers(tmp_path, requires, ok):
    root = _tree(tmp_path, "5.0.11", journal=("5.0.11", "5.0.10", "5.0.9", "5.0.0"),
                 files={"5.0.0": "5.0.0", "5.0.9": "5.0.0", "5.0.10": "5.0.2", "5.0.11": requires})
    path = str(root / "docs" / "releases" / "v5.0.11.json")
    r = _run(root, "--check", path, "--expect-version", "5.0.11")
    if ok:
        assert r.returncode == 0, r.stderr
    else:
        _refused(r, "5.0.1", "v5.0.10", "5.0.2")
    assert _run(root, "--check", path).returncode == 0, "проверка готового файла без сборки сверяет соседей"


def test_a_later_release_is_not_the_previous_one(tmp_path):
    """Хотфикс прежней ветки выходит после старшего выпуска: предыдущий — старший из тех, что ниже."""
    root = _tree(tmp_path, "5.0.2.1", journal=("5.1.0", "5.0.2", "5.0.0"),
                 files={"5.0.0": "5.0.0", "5.0.2": "5.0.0", "5.1.0": "5.0.2"})
    r = _run(root, "--write")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize(("journal", "files", "named"), [
    (None, {"5.0.0": "5.0.0"}, "docs/CHANGELOG.md"),
    ((), {"5.0.0": "5.0.0"}, "docs/CHANGELOG.md"),
    (("5.0.2", "5.0.0"), {"5.0.0": "5.0.0"}, "v5.0.2.json"),
    (("4.2.0",), {}, "5.0.3"),
], ids=["no-journal", "empty-journal", "no-file", "no-release-of-the-line"])
def test_a_previous_release_that_is_not_known_is_a_refusal(tmp_path, journal, files, named):
    root = _tree(tmp_path, "5.0.3", journal=journal, files=files)
    _refused(_run(root, "--write"), named)


def test_a_previous_description_that_does_not_parse_is_a_refusal(tmp_path):
    root = _tree(tmp_path, "5.0.3", journal=("5.0.2", "5.0.0"), files={"5.0.0": "5.0.0", "5.0.2": "DUMMY"})
    _refused(_run(root, "--write"), "v5.0.2.json")


def test_a_release_that_only_its_file_names_is_previous_too(tmp_path):
    root = _tree(tmp_path, "5.0.3", journal=("5.0.0",), files={"5.0.0": "5.0.0", "5.0.2": "5.0.1"})
    _refused(_run(root, "--write"), "v5.0.2")


@pytest.mark.parametrize("version", ["5.0.0", "5.0.0.10", "4.9.0"], ids=["line", "its-hotfix", "below"])
def test_the_first_release_of_the_line_has_no_previous(tmp_path, version):
    """Выпуски ниже линии — другая линия, их описания прежней формы не читаются и не мешают."""
    root = _tree(tmp_path, version, journal=("4.2.0",), files={})
    shutil.copy(ROOT / "docs" / "releases" / "v4.2.0.json", root / "docs" / "releases")
    r = _run(root, "--write")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize(("requires", "rc"), [("5.0.0", 1), ("5.0.1", 0)], ids=["lower", "same"])
def test_the_build_stops_on_a_lowered_minimum(tmp_path, requires, rc):
    """Файл мог быть правлен руками после инструмента: сборка поставки сверяет минимум сама."""
    root = _tree(tmp_path, "5.0.3", journal=("5.0.3", "5.0.2", "5.0.0"),
                 files={"5.0.0": "5.0.0", "5.0.2": "5.0.1", "5.0.3": requires})
    out = tmp_path / "out"
    out.mkdir()
    build = (ROOT / "build_release.sh").read_text(encoding="utf-8")
    prog = "\n".join(["set -euo pipefail", f'ROOT="{root}"; OUT="{out}"', "log() { :; }", sh_func(build, "build_meta"),
                      "build_meta"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60, env=_env())
    assert r.returncode == rc, r.stdout + r.stderr
    assert (out / "awg-bot-release.json").exists() is (rc == 0), "описание с пониженным минимумом в каталоге сборки"
