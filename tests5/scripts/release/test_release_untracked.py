"""Сборка поставки (`build_release.sh`, `build_bot`): в архив не едет то, чего нет в git.

`awg-bot.tgz` собирается копией каталогов дерева. Файл под `awgbot/`, `tools/`, `conf/`, `install/`, которого git
не знает (правленый шаблон, черновик), уехал бы в публичный архив под подписью, а файлы окружения, базы и
служебные файлы ОС, которые git игнорирует, — тем более: в них токен и ключи. Функции — настоящие, из
build_release.sh; дерево — маленький репозиторий во временном каталоге.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from tests5.kit.shell import sh_func

pytestmark = [pytest.mark.unit,
              pytest.mark.skipif(shutil.which("git") is None, reason="нет git: сверка с индексом без него не идёт")]

BUILD = (Path(__file__).resolve().parents[3] / "build_release.sh").read_text(encoding="utf-8")
TRACKED = {
    "awgbot/__init__.py": "", "awgbot/agent/x.py": "# DUMMY\n", "tools/t.py": "# DUMMY\n",
    "conf/agent.yaml": "DUMMY: 1\n", "install/a.sh": "#!/bin/sh\n", "install/lib/b.sh": "# DUMMY\n",
    "install/awg.lock": "AWG_GENERATION=2\n", "install/gw-wg-allow.list": "DUMMY\n", "awg-bot.sh": "#!/bin/bash\n",
    "requirements.txt": "x\n", "requirements.lock": "x==1 \\\n    --hash=sha256:DUMMY\n", "docs/README-bot.md": "DUMMY\n",
    ".gitignore": ".env\n.DS_Store\n*.db\n*.db-wal\n",
}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=DUMMY", "-c", "user.email=dummy@example.org", *args],
                   check=True, capture_output=True, timeout=30, env=_env(root))


def _env(root: Path) -> dict:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(root.parent), "GIT_CONFIG_NOSYSTEM": "1",
            "TMPDIR": str(root.parent)}


def _tree(tmp_path: Path, *, git: bool = True) -> Path:
    root = tmp_path / "src"
    for name, body in TRACKED.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    if git:
        _git(root, "init", "-q")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "DUMMY")
    return root


def _build(root: Path) -> tuple[subprocess.CompletedProcess, Path]:
    out = root.parent / "out"
    out.mkdir(exist_ok=True)
    prog = "\n".join(["set -euo pipefail", f'ROOT="{root}"; OUT="{out}"; TAR_FLAGS=""', "log() { :; }",
                      "_count() { echo 0; }", *(sh_func(BUILD, n) for n in ("_stage_copy", "_targz", "build_bot")),
                      "build_bot"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60, env=_env(root))
    return r, out / "awg-bot.tgz"


def _names(tgz: Path) -> set[str]:
    with tarfile.open(tgz) as tf:
        return {n.removeprefix("./") for n in tf.getnames()}


@pytest.mark.parametrize("stray", ["conf/DUMMY-local.yaml", "awgbot/agent/draft.py", "tools/notes.txt",
                                   "install/lib/try.sh"])
def test_a_file_unknown_to_git_stops_the_build_by_its_name(tmp_path, stray):
    root = _tree(tmp_path)
    (root / stray).write_text("DUMMY\n", encoding="utf-8")
    r, tgz = _build(root)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "в каталогах поставки файлы вне git" in r.stderr and stray in r.stderr.splitlines(), r.stderr
    assert not tgz.exists(), "архив собран с файлом вне git"


def test_ignored_env_store_and_database_files_do_not_ride_in_the_archive(tmp_path):
    """Игнорируемые git файлы сборку не останавливают (их не знает и индекс), но в архив не едут: `.env` —
    токен, `*.db` — ключи устройств, `.DS_Store` — мусор ОС."""
    root = _tree(tmp_path)
    for name in ("awgbot/.DS_Store", "awgbot/agent/.DS_Store", "conf/.env", "tools/.env", "awgbot/agent/local.db",
                 "awgbot/agent/local.db-wal"):
        (root / name).write_text("DUMMY=secret\n", encoding="utf-8")
    r, tgz = _build(root)
    assert r.returncode == 0, r.stdout + r.stderr
    names = _names(tgz)
    leaked = {n for n in names if Path(n).name in (".DS_Store", ".env") or ".db" in Path(n).name}
    assert not leaked, f"в архив поставки уехали: {sorted(leaked)}"
    assert {"awgbot/agent/x.py", "conf/agent.yaml", "tools/t.py", "install/lib/b.sh"} <= names, sorted(names)


def test_the_tracked_tree_builds(tmp_path):
    root = _tree(tmp_path)
    r, tgz = _build(root)
    assert r.returncode == 0 and r.stderr == "", r.stdout + r.stderr
    assert {"awgbot/__init__.py", "awgbot/agent/x.py", "awg-bot.sh", "requirements.lock"} <= _names(tgz)


def test_a_tree_without_git_builds_as_it_is(tmp_path):
    """Дерево без git (распакованный архив проекта) сверять не с чем — собирается как есть."""
    root = _tree(tmp_path, git=False)
    (root / "conf" / "DUMMY-local.yaml").write_text("DUMMY\n", encoding="utf-8")
    r, tgz = _build(root)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "conf/DUMMY-local.yaml" in _names(tgz)
