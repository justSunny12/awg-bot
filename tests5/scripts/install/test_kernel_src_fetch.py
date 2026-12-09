"""install/awg-kernel-install.sh `install`: отказ загрузки исходников по манифесту.

Режим `install` зовёт обновление (`install/lib/update.sh`), не служба хоста; код причины печатается по общему
правилу строк причин скриптов. Цена ошибки: отказ `curl` внутри `$(fetch …)` (errexit в подстановке не
наследуется) шёл дальше к сверке sha256 файла, которого нет, — человек у терминала читал «файл не тот» вместо
«не скачан».
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import fake_cmd
from tests5.scripts.install.test_awg_kernel_manifest import KERNEL, _lock_file

pytestmark = pytest.mark.unit


def _kernel_install(tmp_path: Path) -> subprocess.CompletedProcess:
    """`install` на хосте без модуля и тулз: зависимости есть, заголовки ядра есть, загрузка исходников
    отказала."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls.log"
    for prog in ("modinfo", "awg"):
        fake_cmd(bin_dir / prog, "#!/bin/sh\nexit 1\n")
    fake_cmd(bin_dir / "apt-get", f'#!/bin/sh\necho "apt-get $*" >> "{calls}"\nexit 0\n')
    fake_cmd(bin_dir / "curl", f'#!/bin/sh\necho "curl $*" >> "{calls}"\nexit 22\n')
    mods = tmp_path / "lib_modules"
    (mods / os.uname().release / "build").mkdir(parents=True)
    (mods / os.uname().release / "build" / "Makefile").write_text("", encoding="utf-8")
    state = tmp_path / "awg.state"
    state.write_text("", encoding="utf-8")
    src = (KERNEL.read_text(encoding="utf-8")
           .replace('"/sys/module/$MODULE/version"', f'"{tmp_path}/none"')
           .replace('"/sys/module/$MODULE/srcversion"', f'"{tmp_path}/none"')
           .replace("/lib/modules/$krel/build", f"{mods}/$krel/build")
           # права подменяются проверкой, а не запуском от root
           .replace('[[ "$PLAN" -eq 1 || "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"', ":"))
    run_me = tmp_path / "kernel.sh"
    run_me.write_text(src, encoding="utf-8")
    env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", AWG_LOCK=str(_lock_file(tmp_path)),
               AWG_STATE=str(state), SRC_CACHE=str(tmp_path / "awg-src"))
    r = subprocess.run(["bash", str(run_me), "install"], capture_output=True, text=True, env=env)
    assert "curl " in calls.read_text(encoding="utf-8"), r.stdout + r.stderr
    return r


def test_a_failed_source_download_is_refused_with_its_own_code(tmp_path):
    """Отказ загрузки — своя причина, а не выход без строки и не «sha256 не совпал» о файле, которого нет."""
    r = _kernel_install(tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "ОШИБКА[src_fetch]]" in r.stderr and "ОШИБКА[sha_mismatch]" not in r.stderr, r.stdout + r.stderr
