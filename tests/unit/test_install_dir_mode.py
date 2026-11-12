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

from tests import botscript
from tests.unit.test_guest_nonroot_script import _Zone

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
ZONE = (ROOT / "install" / "reserve-zone-setup.sh").read_text(encoding="utf-8")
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


@pytest.mark.parametrize("lib", ["update.sh", "restore.sh"])
def test_every_copy_of_new_code_into_the_install_directory_opens_it(lib):
    text = (ROOT / "install" / "lib" / lib).read_text(encoding="utf-8")
    lines = text.splitlines()
    copies = [i for i, ln in enumerate(lines) if re.search(r'cp -a "\$\w+"/\. "\$INSTALL_DIR"/', ln)]
    assert copies, f"{lib}: раскладка кода не найдена — разбор сломался"
    for i in copies:
        assert lines[i + 1].strip() == "install_dir_open", f"{lib}:{i + 1}: после раскладки кода каталог не открыт"


def test_the_installer_opens_the_directory_on_both_ways_of_laying_the_code():
    places = [m.end() for m in re.finditer(r'(?:cp -a "\$SRC_ROOT"/\. "\$INSTALL_DIR"/ \)|tar xzf "\$TGZ" -C "\$INSTALL_DIR"[^\n]*)\n', INSTALLER)]
    assert len(places) == 2, "раскладка кода в установщике не найдена — разбор сломался"
    for at in places:
        nxt = INSTALLER[at:].splitlines()[:2]
        assert any(ln.strip().startswith('chmod 0755 "$INSTALL_DIR"') for ln in nxt), nxt


# ── подготовка гостевой зоны ─────────────────────────────────────────────────

def test_the_zone_opens_a_closed_code_directory_for_the_guest(tmp_path):
    z = _Zone(tmp_path)
    opt = tmp_path / "opt"
    opt.mkdir(mode=0o700)
    r = z.run("guest_code_open")
    assert r.returncode == 0, r.stderr
    assert _mode(opt) & 0o555 == 0o555 and _mode(opt) & 0o022 == 0, oct(_mode(opt))


def test_no_code_directory_and_a_link_in_its_place_are_left_alone(tmp_path):
    z = _Zone(tmp_path)
    assert z.run("guest_code_open").returncode == 0                # каталога нет — не отказ подготовки
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    (tmp_path / "opt").symlink_to(real)
    assert z.run("guest_code_open").returncode == 0
    assert _mode(real) == 0o700, "режим выставлен по ссылке"


def test_the_take_opens_the_code_directory_before_the_guest_is_started():
    body = _fn(ZONE, "cmd_take")
    hand, opened = body.index("guest_hand "), body.index("guest_code_open")
    started = [m.start() for m in re.finditer(r"systemctl[^\n]*(?:start|restart)[^\n]*", body)]
    assert hand < opened
    assert started and all(opened < s for s in started if "guest" in body[s:body.find("\n", s)].lower()), \
        "гость запускается раньше, чем каталог кода открыт"
