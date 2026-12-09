"""Уборка после обновления (`update_cleanup_drop`, подпись в `update_work_drop`): прочь — только свой временный
каталог установщика (с отметкой, которую кладёт он сам); каталог, где лежал архив человека, остаётся целиком;
путь из окружения `AWG_UPDATE_CLEANUP` с «..» не уходит под `rm`.

Цена ошибки: архив человека в `/tmp/<каталог>/` рядом с его же файлами — `rm -rf` уносил каталог целиком;
`/tmp/x/..` — это `/tmp`, `/tmp/../<что угодно>` — любой каталог хоста, а шаблон `/tmp/*` пропускает оба.
Для путей с «..» `rm` подставной — журнал аргументов, без удаления; каталоги в /tmp — настоящие, свои у теста.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests5.kit.shell import flat, tmp_env
from tests5.scripts.update.test_cli_script import _extract_func

pytestmark = pytest.mark.unit


def _mark() -> str:
    m = re.search(r'^UPDATE_OWN_MARK="([^"]+)"$', flat(), re.M)
    assert m, "в update.sh нет отметки своего каталога"
    return m.group(1)


def _drop(tmp_path, path: str, *, fake_rm: bool) -> tuple[list[str], str]:
    calls = tmp_path / "calls"
    script = flat()
    prog = "\n".join([
        "set -euo pipefail",
        'log() { echo "LOG $*"; }',
        *([f'rm() {{ echo "rm $*" >> "{calls}"; }}'] if fake_rm else []),
        f'UPDATE_OWN_MARK="{_mark()}"',
        _extract_func(script, "own_tmp_marked"), _extract_func(script, "update_cleanup_drop"),
        _extract_func(script, "update_work_drop"),
        f'AWG_UPDATE_CLEANUP="{path}"',
        "update_cleanup_drop; update_work_drop",
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=tmp_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    got = calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []
    return got, r.stdout


@pytest.fixture
def folder():
    base = Path(tempfile.mkdtemp(dir="/tmp", prefix="awgt-clean-"))
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


@pytest.mark.parametrize("path", ["/tmp/awg-x/..", "/tmp/../etc", "/tmp/../etc/hosts", "/tmp/a/../../etc"])
def test_a_path_with_dots_is_left_and_said_so(tmp_path, path):
    calls, out = _drop(tmp_path, path, fake_rm=True)
    assert calls == [], calls
    assert any(ln.startswith("LOG ") and path in ln for ln in out.splitlines()), out


def test_the_folder_of_the_archive_of_a_person_stays_whole(tmp_path, folder):
    (folder / "awg-bot.tgz").write_bytes(b"DUMMY archive")
    (folder / "notes.txt").write_text("DUMMY", encoding="utf-8")
    _calls, out = _drop(tmp_path, str(folder), fake_rm=False)
    assert sorted(p.name for p in folder.iterdir()) == ["awg-bot.tgz", "notes.txt"]
    assert any(ln.startswith("LOG ") and str(folder) in ln for ln in out.splitlines()), out


def test_the_own_temporary_folder_of_the_installer_goes(tmp_path, folder):
    (folder / _mark()).write_bytes(b"")
    (folder / "awg-bot.tgz").write_bytes(b"DUMMY archive")
    _drop(tmp_path, str(folder), fake_rm=False)
    assert not folder.exists()


def test_a_link_to_an_own_folder_is_not_followed(tmp_path, folder):
    (folder / _mark()).write_bytes(b"")
    link = Path(f"{folder}-link")
    link.symlink_to(folder)
    try:
        _drop(tmp_path, str(link), fake_rm=False)
        assert link.is_symlink() and (folder / _mark()).exists()
    finally:
        link.unlink(missing_ok=True)


def test_a_path_outside_tmp_is_not_touched(tmp_path):
    calls, out = _drop(tmp_path, "/var/lib/awg-bot", fake_rm=True)
    assert calls == [] and "LOG" not in out, (calls, out)


def test_an_own_folder_outside_tmp_is_not_touched(tmp_path):
    """Каталог с отметкой вне /tmp (например, `mktemp -d` при `TMPDIR=/var/tmp`) — не под `rm -rf`."""
    base = Path(tempfile.mkdtemp(dir="/var/tmp", prefix="awgt-clean-"))
    try:
        (base / _mark()).write_bytes(b"")
        calls, out = _drop(tmp_path, str(base), fake_rm=True)
        assert calls == [] and "LOG" not in out, (calls, out)
        assert (base / _mark()).exists()
    finally:
        shutil.rmtree(base, ignore_errors=True)


@pytest.mark.parametrize("path", ["/tmp//", "/tmp/a/b", "/tmp/"])
def test_only_a_direct_child_of_tmp_is_taken(tmp_path, path):
    """`/tmp//` прошёл бы проверку владельца (/tmp — root), а отметку прямо в /tmp может положить любой."""
    calls, out = _drop(tmp_path, path, fake_rm=True)
    assert calls == [] and "LOG" not in out, (calls, out)
