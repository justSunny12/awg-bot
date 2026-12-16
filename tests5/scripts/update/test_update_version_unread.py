"""Версия, которую не прочитать: `tree_version`/`compat_floor` отдают пустой вывод с кодом 0, а решает
вызывающий своей веткой.

Цена ошибки: код sed (файла нет) под `set -e` обрывает вызывающего на простом присваивании мимо его
ветки: архив без версии уходит отказом без слова о причине, а старт службы с отметкой второй половины и без
прежнего кода падает раньше, чем снимет отметку, — и разбирает её на каждом следующем старте.
"""
from __future__ import annotations

import io
import shutil
import subprocess
import tarfile

import pytest

from tests5.kit.shell import flat, tmp_env
from tests5.scripts.update.test_cli_script import _extract_func
from tests5.scripts.update.test_update_post_reboot import _boot, _line, _reboot_at

pytestmark = pytest.mark.unit

FUNCS = ("locate_tgz", "compat_floor", "tree_version", "version_lt", "update_first_exit",
         "update_work_drop", "parts_stop", "cmd_update")


def test_both_readers_give_empty_output_and_code_zero_on_a_missing_file(tmp_path):
    script = flat()
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{tmp_path}/none"',
        _extract_func(script, "tree_version"), _extract_func(script, "compat_floor"),
        f'v="$(tree_version "{tmp_path}/none")"; f="$(compat_floor)"; g="$(compat_floor "{tmp_path}/none")"',
        'echo "got:[$v][$f][$g]"',
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=tmp_env(tmp_path))
    assert r.returncode == 0 and "got:[][][]" in r.stdout, r.stdout + r.stderr


def _archive_without_version(path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        ti = tarfile.TarInfo("awg-bot/awgbot/__main__.py"); ti.size = 0; tar.addfile(ti, io.BytesIO(b""))
    path.write_bytes(buf.getvalue())


def test_an_archive_without_a_version_is_refused_by_word_before_the_service_stops(tmp_path):
    inst = tmp_path / "opt"; (inst / "awgbot" / "core").mkdir(parents=True)
    (inst / "awgbot" / "core" / "compat.py").write_text('COMPAT_FLOOR = "5.0.0"\n', encoding="utf-8")
    (inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.0"\n', encoding="utf-8")
    before = sorted(p.relative_to(inst).as_posix() for p in inst.rglob("*"))
    tgz = tmp_path / "awg-bot.tgz"
    _archive_without_version(tgz)
    calls = tmp_path / "calls"
    script = flat()
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path}/data"; SERVICE=awg-bot; AGENT_SERVICE=awg-agent; AWG_UPDATE_KEEP=1',
        f'SELF_DIR="{tmp_path}"',
        'log() { echo "LOG $*"; }; die() { echo "DIE $*" >&2; exit 1; }; warn() { echo "WARN $*" >&2; }',
        "require_root() { :; }; require_installed() { :; }; ensure_python() { :; }; chown() { :; }",
        "update_lock() { :; }; update_mark_clear() { :; }; jobs_probe() { :; }; prev_return_settle() { :; }; prev_return_left_refuse() { :; }",
        "update_signature_gate() { :; }; note_installed_digest() { :; }; ensure_resolver_sets() { :; }; ensure_fw_tools() { :; }",
        "confirm() { return 1; }",
        f'systemctl() {{ echo "systemctl $*" >> "{calls}"; [[ "$1" == stop ]] && exit 0; }}',
        *(_extract_func(script, f) for f in FUNCS),
        f'cmd_update --unsigned "{tgz}"',
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=tmp_env(tmp_path))
    dies = [ln for ln in r.stderr.splitlines() if ln.startswith("DIE ")]
    assert r.returncode == 1 and dies and "__version__.py" in dies[-1], r.stdout + r.stderr
    assert not calls.exists(), "сервис тронут до отказа"
    assert sorted(p.relative_to(inst).as_posix() for p in inst.rglob("*")) == before, "код подменён"


def test_a_second_half_mark_without_the_previous_code_is_dropped_at_service_start(tmp_path):
    host = _line(tmp_path)
    _reboot_at(host, "ensure_host_autostart")
    assert (host.rootdir / "update-post").exists() and (host.inst / ".prev-code").is_dir()
    shutil.rmtree(host.inst / ".prev-code")
    r = _boot(host)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (host.rootdir / "update-post").exists(), "отметка пережила старт"
    assert host.whose() == "new"
