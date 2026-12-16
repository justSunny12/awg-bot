"""Версия, которую не прочитать, там, где раньше `set -e` молча обрывал: прежний код без версии у сторожа
обновления — неполный, откат не идёт, новая версия остаётся; у `awg-bot update` линия совместимости
установленного кода не прочитана — отказ словами до остановки сервиса, а не пропуск проверки «ниже линии».

Цена ошибки: откат на дерево неизвестной версии без сверки снимка данных (и доводка засчитала бы его удачей);
обновление ниже линии совместимости без единого слова.
"""
from __future__ import annotations

import io
import subprocess
import tarfile

import pytest

from tests5.kit.shell import flat, tmp_env
from tests5.scripts.update.test_cli_script import _extract_func
from tests5.scripts.update.test_update_guard import _Host

pytestmark = pytest.mark.unit

FUNCS = ("locate_tgz", "compat_floor", "tree_version", "version_lt", "update_first_exit",
         "update_work_drop", "parts_stop", "cmd_update")


def test_a_previous_code_without_a_version_is_not_brought_back(tmp_path):
    host = _Host(tmp_path)
    host.post_update()
    (host.inst / ".prev-code" / "awgbot" / "__version__.py").unlink()
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard")
    assert r.returncode == 1, r.stdout + r.stderr       # как прочие отказы отката: новая версия остаётся
    assert host.whose() == "new", "откат на прежний код неизвестной версии"
    assert "systemctl stop awg-bot" not in host.log()
    for name in ("update-guard", "update-rolled-back"):
        assert not (host.data / name).exists(), name


def _archive(path, version: str) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in (("awg-bot/awgbot/__main__.py", b""),
                           ("awg-bot/awgbot/__version__.py", f'__version__ = "{version}"\n'.encode())):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
    path.write_bytes(buf.getvalue())


def test_an_unread_compat_line_of_the_installed_code_is_refused_by_word_before_the_service_stops(tmp_path):
    inst = tmp_path / "opt"
    (inst / "awgbot" / "core").mkdir(parents=True)
    (inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.0"\n', encoding="utf-8")
    before = sorted(p.relative_to(inst).as_posix() for p in inst.rglob("*"))
    tgz = tmp_path / "awg-bot.tgz"
    _archive(tgz, "5.0.1")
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
    assert r.returncode == 1 and dies and "compat.py" in dies[-1], r.stdout + r.stderr
    assert not calls.exists(), "сервис тронут до отказа"
    assert sorted(p.relative_to(inst).as_posix() for p in inst.rglob("*")) == before, "код подменён"
