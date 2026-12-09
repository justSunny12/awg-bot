"""Уборка поставки после первой установки (awg-bot.sh `cleanup_delivery`): каталог распаковки во временном
уходит, только если его завёл установщик (его отметка внутри, та же, что у уборки после обновления); каталог,
куда поставку распаковал человек, остаётся целиком со строкой в журнале. Установщик кладёт отметку в свой
каталог трубы, а в каталог кода она не попадает.

Цена ошибки: `rm -rf` по одному признаку «путь в /tmp» уносил каталог человека вместе с его файлами.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests5.kit.shell import flat
from tests5.scripts._parts import CLI, INSTALLER, _func

pytestmark = pytest.mark.unit


def _mark() -> str:
    m = re.search(r'^UPDATE_OWN_MARK="([^"]+)"$', flat(), re.M)
    assert m, "в update.sh нет отметки своего каталога"
    return m.group(1)


def _clean(path: Path, tgz: Path | None = None) -> subprocess.CompletedProcess:
    prog = "\n".join(["set -euo pipefail", 'log() { echo "LOG $*"; }', f'UPDATE_OWN_MARK="{_mark()}"',
                      _func(flat(), "own_tmp_marked"), _func(CLI, "cleanup_delivery"), 'cleanup_delivery "$1" "$2"'])
    return subprocess.run(["bash", "-c", prog, "t", str(path), str(tgz or "")], capture_output=True, text=True, timeout=20,
                          env={"PATH": "/usr/bin:/bin"})


@pytest.fixture
def folder():
    base = Path(tempfile.mkdtemp(dir="/tmp", prefix="awgt-deliv-"))
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_a_delivery_unpacked_by_a_person_in_tmp_stays_whole(folder):
    (folder / "awg-bot.sh").write_text("DUMMY\n", encoding="utf-8")
    (folder / "notes.txt").write_text("DUMMY\n", encoding="utf-8")
    r = _clean(folder)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in folder.iterdir()) == ["awg-bot.sh", "notes.txt"]
    assert [ln for ln in r.stdout.splitlines() if ln.startswith("LOG ") and ln.endswith(str(folder))], r.stdout


def test_the_own_unpack_folder_of_the_installer_goes(folder):
    (folder / _mark()).write_bytes(b"")
    (folder / "awg-bot.sh").write_text("DUMMY\n", encoding="utf-8")
    r = _clean(folder)
    assert r.returncode == 0, r.stderr
    assert not folder.exists()


def test_a_link_to_an_own_folder_is_not_followed(folder):
    (folder / _mark()).write_bytes(b"")
    link = Path(f"{folder}-link")
    link.symlink_to(folder)
    try:
        _clean(link)
        assert link.is_symlink() and (folder / _mark()).exists()
    finally:
        link.unlink(missing_ok=True)


def test_the_installer_marks_its_pipe_folder_and_keeps_the_mark_out_of_the_code():
    made = 'SRC_ROOT="$(mktemp -d /tmp/awg-bot-install.XXXXXX)"\n'
    assert INSTALLER.count(made) == 1
    after = INSTALLER.split(made, 1)[1].splitlines()[:4]
    assert [ln for ln in after if f'"$SRC_ROOT/{_mark()}"' in ln and ln.strip().startswith(": >")], after
    copy = INSTALLER.index('cp -a "$SRC_ROOT"/. "$INSTALL_DIR"/')
    assert f'rm -f "$INSTALL_DIR/{_mark()}"' in INSTALLER[copy:copy + 300], "отметка уехала в каталог кода"


def test_the_archive_of_a_person_beside_the_delivery_stays(folder, tmp_path):
    """Архив, скачанный файлом рядом с поставкой (или названный в команде), — человека: уборка его не трогает."""
    (folder / _mark()).write_bytes(b"")
    dl = tmp_path / "dl"
    dl.mkdir()
    tgz = dl / "awg-bot.tgz"
    tgz.write_bytes(b"DUMMY archive")
    (dl / "awg-bot.tgz.sig").write_bytes(b"DUMMY signature")
    r = _clean(folder, tgz)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in dl.iterdir()) == ["awg-bot.tgz", "awg-bot.tgz.sig"]
    assert [ln for ln in r.stdout.splitlines() if ln.startswith("LOG ") and ln.endswith(str(tgz))], r.stdout


def test_an_archive_in_an_own_folder_goes_with_its_signature(folder, tmp_path):
    own = Path(tempfile.mkdtemp(dir="/tmp", prefix="awgt-own-"))
    try:
        (own / _mark()).write_bytes(b"")
        tgz = own / "awg-bot.tgz"
        tgz.write_bytes(b"DUMMY archive")
        (own / "awg-bot.tgz.sig").write_bytes(b"DUMMY signature")
        r = _clean(tmp_path / "none", tgz)
        assert r.returncode == 0, r.stderr
        assert sorted(p.name for p in own.iterdir()) == [_mark()]
    finally:
        shutil.rmtree(own, ignore_errors=True)


def test_the_installer_file_of_a_person_stays(tmp_path):
    """Установщик, запущенный из поставки человека, — его файл: уборка его не трогает."""
    mine = tmp_path / "delivery" / "install"
    mine.mkdir(parents=True)
    script = mine / "awg-bot-install.sh"
    script.write_text("DUMMY\n", encoding="utf-8")
    r = _clean(script)
    assert r.returncode == 0, r.stderr
    assert script.is_file()


def test_a_sticky_folder_with_a_mark_is_not_own(folder):
    """Каталог с битом sticky (как /tmp и /var/tmp) общий: отметку в него кладёт любой."""
    (folder / _mark()).write_bytes(b"")
    (folder / "notes.txt").write_text("DUMMY\n", encoding="utf-8")
    folder.chmod(0o1700)
    r = _clean(folder)
    assert r.returncode == 0, r.stderr
    assert (folder / "notes.txt").is_file()


def test_the_installer_hands_over_no_file_of_its_own_and_keeps_the_pipe_archive_out_of_the_code():
    assert '--cleanup "$CLEANUP_DIR" "$TGZ"' in INSTALLER
    copy = INSTALLER.index('cp -a "$SRC_ROOT"/. "$INSTALL_DIR"/')
    assert 'rm -f "$INSTALL_DIR/awg-bot.tgz" "$INSTALL_DIR/awg-bot.tgz.sig"' in INSTALLER[copy:copy + 800]
