"""Временный каталог под архив поставки, который заводит установщик, несёт отметку `.awg-bot-installer-tmp`:
уборка после обновления (`install/lib/update.sh`) удаляет каталог архива только с этой отметкой.

Цена ошибки: без отметки уборка не узнаёт свой каталог — либо оставляет его, либо, решая по одному «/tmp»,
уносит каталог, куда архив положил человек, вместе с его файлами.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests5.scripts._parts import INSTALLER, _func

pytestmark = pytest.mark.unit

# имя отметки — то же, что ждёт уборка обновления (UPDATE_OWN_MARK)
MARK = ".awg-bot-installer-tmp"


def _bash(prog: str, tmp: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", "set -euo pipefail\n" + prog], capture_output=True, text=True, timeout=20,
                          env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp)})


def test_the_archive_moved_out_of_the_delivery_lies_in_a_marked_directory(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "awg-bot.tgz").write_bytes(b"DUMMY")
    (src / "awg-bot.tgz.sig").write_bytes(b"DUMMY")
    prog = "\n".join([_func(INSTALLER, "own_tmp_dir"), _func(INSTALLER, "tgz_out_of_src"),
                      f'TGZ="{src / "awg-bot.tgz"}"', "tgz_out_of_src", 'echo "$TGZ"'])
    r = _bash(prog, tmp_path)
    assert r.returncode == 0, r.stderr
    tgz = Path(r.stdout.strip())
    try:
        assert tgz.parent != src and tgz.is_file() and (tgz.parent / "awg-bot.tgz.sig").is_file(), r.stdout
        assert (tgz.parent / MARK).is_file(), "каталог архива без отметки установщика"
    finally:
        shutil.rmtree(tgz.parent, ignore_errors=True)


def test_the_own_directory_is_fresh_and_marked(tmp_path):
    prog = _func(INSTALLER, "own_tmp_dir") + "\nown_tmp_dir\n"
    first, second = (Path(_bash(prog, tmp_path).stdout.strip()) for _ in range(2))
    try:
        assert first != second and first.is_dir()
        assert sorted(p.name for p in first.iterdir()) == [MARK], "в своём каталоге лишнее или нет отметки"
    finally:
        for d in (first, second):
            shutil.rmtree(d, ignore_errors=True)


def test_every_directory_made_for_the_archive_is_the_marked_one():
    assert "$(mktemp -d)/awg-bot.tgz" not in INSTALLER, "каталог под архив заведён без отметки"
    assert INSTALLER.count('"$(own_tmp_dir)" || die "$OWN_TMP_WHY"') == 4, "мест, где заводится каталог под архив, не четыре"


def _refused(tmp: Path, mktemp_body: str) -> tuple[subprocess.CompletedProcess, Path]:
    """`tgz_out_of_src` с подставным `mktemp`; `cp` — журнал: архив ушёл бы в каталог, которого нет."""
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    journal = tmp / "cp.log"
    for name, body in (("mktemp", mktemp_body), ("cp", f'echo "cp $*" >> "{journal}"\n')):
        (bin_dir / name).write_text("#!/bin/sh\n" + body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    src = tmp / "src"
    src.mkdir()
    (src / "awg-bot.tgz").write_bytes(b"DUMMY")
    prog = "\n".join(["set -euo pipefail", 'die() { echo "DIE $*"; exit 1; }', 'OWN_TMP_WHY="DUMMY"',
                      _func(INSTALLER, "own_tmp_dir"), _func(INSTALLER, "tgz_out_of_src"),
                      f'TGZ="{src / "awg-bot.tgz"}"', "tgz_out_of_src", "echo AFTER"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin", "TMPDIR": str(tmp)})
    return r, journal


def test_a_refused_mktemp_stops_the_installer_by_word_and_nothing_goes_to_the_root(tmp_path):
    r, journal = _refused(tmp_path, "exit 1\n")
    assert r.returncode == 1 and "DIE" in r.stdout and "AFTER" not in r.stdout, r.stdout + r.stderr
    assert not journal.exists(), "архив копировался в каталог, которого нет"
    assert MARK not in r.stderr, "отметку пытались положить в корень"


def test_a_mark_that_cannot_be_written_refuses_too(tmp_path):
    gone = tmp_path / "gone" / "x"                     # каталога нет — отметка не ляжет и у root
    r, journal = _refused(tmp_path, f'echo "{gone}"\n')
    assert r.returncode == 1 and "DIE" in r.stdout and "AFTER" not in r.stdout, r.stdout + r.stderr
    assert not journal.exists()


def test_the_own_directory_is_a_direct_child_of_tmp_whatever_tmpdir_says():
    """Уборка после обновления берёт только прямого потомка /tmp: каталог по `TMPDIR=/var/tmp` остался бы навсегда."""
    prog = "set -euo pipefail\n" + _func(INSTALLER, "own_tmp_dir") + "\nown_tmp_dir\n"
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20,
                       env={"PATH": "/usr/bin:/bin", "TMPDIR": "/var/tmp"})
    made = Path(r.stdout.strip())
    try:
        assert r.returncode == 0, r.stderr
        assert made.parent == Path("/tmp") and (made / MARK).is_file(), made
    finally:
        if str(made).startswith(("/tmp/", "/var/tmp/")):
            shutil.rmtree(made, ignore_errors=True)
