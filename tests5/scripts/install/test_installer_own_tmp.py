"""Временный каталог под архив поставки, который заводит установщик, несёт отметку `.awg-bot-installer-tmp`:
уборка после обновления (`install/lib/update.sh`) удаляет каталог архива только с этой отметкой.

Цена ошибки: без отметки уборка не узнаёт свой каталог — либо оставляет его, либо, решая по одному «/tmp»,
уносит каталог, куда архив положил человек, вместе с его файлами.
"""
from __future__ import annotations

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
    assert tgz.parent != src and tgz.is_file() and (tgz.parent / "awg-bot.tgz.sig").is_file(), r.stdout
    assert (tgz.parent / MARK).is_file(), "каталог архива без отметки установщика"


def test_the_own_directory_is_fresh_and_marked(tmp_path):
    prog = _func(INSTALLER, "own_tmp_dir") + "\nown_tmp_dir\n"
    first, second = (Path(_bash(prog, tmp_path).stdout.strip()) for _ in range(2))
    assert first != second and first.is_dir()
    assert sorted(p.name for p in first.iterdir()) == [MARK], "в своём каталоге лишнее или нет отметки"


def test_every_directory_made_for_the_archive_is_the_marked_one():
    assert "$(mktemp -d)/awg-bot.tgz" not in INSTALLER, "каталог под архив заведён без отметки"
    assert INSTALLER.count("$(own_tmp_dir)/awg-bot.tgz") == 3, "мест, где заводится каталог под архив, не три"
