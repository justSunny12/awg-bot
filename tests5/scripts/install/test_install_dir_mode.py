"""Каталог кода установки открыт на вход не только root.

Юнит гостевого экземпляра работает своим пользователем и заходит в каталог
кода (`WorkingDirectory`, `ExecStart` из его окружения python). Режим каталога
приезжает из архива поставки: раскладка кода копирует корень архива вместе с
его режимом (`cp -a <корень>/. <каталог установки>/`), а корень сборки — каталог
`mktemp -d`, то есть 0700. С таким каталогом гость не стартует вовсе (отказ
входа в рабочий каталог), и переезд пользователей на резерв срывается.

Цена ошибки: сервер исправен, пара сопряжена, а резерв в аварию пользователей
не принимает — «резерв не взял право отвечать».

Закрыто в четырёх местах, каждое — своим тестом: корень архива собирается 0755;
раскладка кода при установке, обновлении и восстановлении ставит каталогу 0755
сама (архив прежнего выпуска несёт 0700, а каталог распаковки — каталог `mktemp`);
подготовка гостевой зоны перед запуском гостя открывает каталог на вход
(установка, обновлённая прежним кодом).
"""
from __future__ import annotations

import re
import stat
import subprocess
from pathlib import Path

import pytest

from tests5.kit import shell as botscript

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
INSTALLER = (ROOT / "install" / "awg-bot-install.sh").read_text(encoding="utf-8")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _fn(text: str, name: str) -> str:
    m = re.search(rf"^{name}\(\) \{{.*?^\}}$", text, re.S | re.M)
    assert m, f"нет функции {name}"
    return m.group(0)


# ── корень архива ────────────────────────────────────────────────────────────

def test_the_stage_of_the_release_archive_is_opened_before_anything_is_copied_into_it():
    text = (ROOT / "build_release.sh").read_text(encoding="utf-8")
    body = _fn(text, "build_bot")
    made, opened, first_copy = body.index('mktemp -d'), body.index('chmod 0755 "$s"'), body.index("_stage_copy")
    assert made < opened < first_copy, "корень архива получает режим не сразу после создания"


# ── раскладка кода ───────────────────────────────────────────────────────────

def test_the_code_directory_is_opened_after_a_copy_from_an_archive_with_a_closed_root(tmp_path):
    src, dest = tmp_path / "src", tmp_path / "opt"
    src.mkdir(mode=0o700)
    (src / "awg-bot.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    dest.mkdir(mode=0o755)
    prog = ('log() { printf "%s\\n" "$*"; }\n' + _fn(botscript.flat(), "install_dir_open")
            + f'\nINSTALL_DIR="{dest}"\ncp -a "{src}"/. "$INSTALL_DIR"/\n'
            + 'stat_before="$(ls -ld "$INSTALL_DIR" | cut -c1-10)"\ninstall_dir_open\necho "$stat_before"\n')
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "drwx------", "условие теста: копия корня переносит его режим на каталог установки"
    assert _mode(dest) == 0o755


def test_a_directory_that_can_not_be_opened_is_a_line_and_not_a_refusal(tmp_path):
    prog = ('log() { printf "%s\\n" "$*"; }\n' + _fn(botscript.flat(), "install_dir_open")
            + f'\nINSTALL_DIR="{tmp_path}/none"\ninstall_dir_open\necho "rc=$?"\n')
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "rc=0" in r.stdout and str(tmp_path / "none") in r.stdout, r.stdout + r.stderr


def test_every_copy_of_new_code_into_the_install_directory_opens_it():
    """Все части обновления: раскладка кода в каталог установки — где бы она ни лежала."""
    found = 0
    for lib in ("update.sh", "updver.sh", "updpost.sh", "updguard.sh", "updhold.sh"):
        lines = (ROOT / "install" / "lib" / lib).read_text(encoding="utf-8").splitlines()
        copies = [i for i, ln in enumerate(lines) if re.search(r'cp -a "\$\w+"/\. "\$INSTALL_DIR"/', ln)]
        found += len(copies)
        for i in copies:
            assert lines[i + 1].strip() == "install_dir_open", f"{lib}:{i + 1}: после раскладки кода каталог не открыт"
    assert found, "раскладка кода в частях обновления не найдена — разбор сломался"


def test_the_installer_opens_the_directory_on_both_ways_of_laying_the_code():
    places = [m.end() for m in re.finditer(r'(?:cp -a "\$SRC_ROOT"/\. "\$INSTALL_DIR"/ \)|tar xzf "\$TGZ" -C "\$INSTALL_DIR"[^\n]*)\n', INSTALLER)]
    assert len(places) == 2, "раскладка кода в установщике не найдена — разбор сломался"
    for at in places:
        nxt = INSTALLER[at:].splitlines()[:2]
        assert any(ln.strip().startswith('chmod 0755 "$INSTALL_DIR"') for ln in nxt), nxt


