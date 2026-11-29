"""Сборщик эталонов восстановления из копии (tests5/fixtures/restore420/golden/).

Запуск руками из корня репозитория:

    .venv/bin/python tests5/fixtures/restore420/build.py

Что делает (тот же путь, что tests5/fixtures/db420/build.py):
  1. `git archive v4.2.0` во временный каталог — дерево тега целиком, с его tests/;
  2. кладёт scenario_restore_420.py и описание scenarios.py в tests/integration/
     этого дерева и запускает на нём pytest тега отдельным интерпретатором
     (PYTHONPATH — дерево тега, окружение чистое);
  3. сценарий снимает по эталону на сценарий описания во временный каталог;
  4. каталог golden/ здесь заменяется целиком — эталона сценария, которого в
     описании больше нет, не остаётся.

Часы сценария и ключи заданы описанием, поэтому пересборка без правки описания
даёт те же байты. Тест (tests5/service/backups/test_restore_golden.py) эталоны не
пересобирает: он сверяет, что каждый сценарий описания имеет эталон, снятый с
этого же описания.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TAG = "v4.2.0"
BOT_TOKEN = "123456789:AA-DUMMY"
ADMIN_ID = "100000001"


def _git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True).stdout


def unpack(dst: Path) -> None:
    subprocess.run(["tar", "-x", "-C", str(dst)], input=_git("archive", TAG), check=True)


def run_scenario(tree: Path, out: Path) -> None:
    integ = tree / "tests" / "integration"
    shutil.copy2(HERE / "scenario_restore_420.py", integ / "test_restore420_scenario.py")
    shutil.copy2(HERE / "scenarios.py", integ / "_restore420_scenarios.py")
    env = {"HOME": os.environ.get("HOME", "/tmp"), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
           "TMPDIR": os.environ.get("TMPDIR", "/tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": str(tree), "PYTHONDONTWRITEBYTECODE": "1",
           "RESTORE420_OUT": str(out), "BOT_TOKEN": BOT_TOKEN, "ADMIN_ID": ADMIN_ID}
    r = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n", "0", "-q", "-x",
                        "tests/integration/test_restore420_scenario.py"], cwd=tree, env=env)
    if r.returncode != 0:
        sys.exit(f"сценарий тега не прошёл (код {r.returncode}) — эталоны не тронуты")


def main() -> None:
    sys.path.insert(0, str(ROOT))
    from tests5.fixtures.restore420 import scenarios
    with tempfile.TemporaryDirectory(prefix="restore420-") as tmp:
        tree, out = Path(tmp) / "tree", Path(tmp) / "out"
        tree.mkdir()
        unpack(tree)
        run_scenario(tree, out)
        names = {s.name for s in scenarios.SCENARIOS}
        got = {p.stem for p in out.glob("*.json")}
        if got != names:
            sys.exit(f"сценарий снял не те эталоны: нет {sorted(names - got)}, лишние {sorted(got - names)}")
        golden = HERE / "golden"
        if golden.exists():
            shutil.rmtree(golden)
        shutil.copytree(out, golden)
        print(f"эталонов: {len(got)}")


if __name__ == "__main__":
    main()
