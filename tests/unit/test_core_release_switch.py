"""
core при смене кода: восстановление копии и обновление (понижение).

- `restore_blocks` (install/lib/restore.sh): блокировки из итога слияния бот
  накладывает через core; при переходе на выпуск копии core остановлен (код
  менялся и под ним) и до старта бота сам не поднимется. Поэтому, если core в
  коде есть (`$INSTALL_DIR/$CORE_MARK`), он поднимается ДО наложения; нет —
  `systemctl` не трогается вовсе. Отказ запуска наложение не отменяет.
- `cmd_update` (install/lib/update.sh): после смены кода на версию БЕЗ core
  (понижение) зовётся `core_state_to_legacy` — до того, как управление уйдёт
  скрипту новой версии (он о core не знает); версия с core — без этого.

Цена ошибки: без core наложение ждёт сокет и отказывает — восстановление
срывается целиком, хотя копия цела. Без возврата в прежний вид после
понижения блокировки держит набор core, который та версия не снимает
(разблокированный пользователь остаётся без связи), а транзит метит
выключенных.

Прогоняются настоящие функции из awg-bot.sh с подставными systemctl и
помощниками, всё — во временном каталоге теста.
"""
from __future__ import annotations

import io
import subprocess
import tarfile
from pathlib import Path

import pytest

from tests.botscript import core_value, flat
from tests.conftest import tmp_env
from tests.unit.test_cli_script import _extract_func

pytestmark = pytest.mark.unit

MARK = core_value("CORE_MARK")
CORE = core_value("CORE_SERVICE")


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


# ── restore_blocks ───────────────────────────────────────────────────────────
def _blocks(script, tmp_path, *, core: bool, start_rc: int = 0) -> tuple[subprocess.CompletedProcess, list[str]]:
    inst = tmp_path / "opt"; inst.mkdir()
    if core:
        (inst / MARK).parent.mkdir(parents=True); (inst / MARK).write_text("# core\n", encoding="utf-8")
    log = tmp_path / "log"
    prog = "\n".join([
        f'INSTALL_DIR="{inst}"; CORE_MARK="{MARK}"; CORE_SERVICE="{CORE}"',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; return {start_rc}; }}',
        f'bot_tool() {{ echo "bot_tool $*" >> "{log}"; }}',
        _extract_func(script, "restore_blocks"),
        f'restore_blocks "{tmp_path}/merge.json"; echo "rc=$?"',
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"})
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, calls


def test_blocks_start_core_first_when_the_code_has_it(script, tmp_path):
    r, calls = _blocks(script, tmp_path, core=True)
    assert "rc=0" in r.stdout, r.stdout + r.stderr
    assert calls == [f"systemctl start {CORE}", f"bot_tool tools.restore_merge --apply-blocks {tmp_path}/merge.json"], \
        f"core не поднят до наложения блокировок: {calls}"


def test_blocks_without_core_in_the_code_do_not_touch_systemd(script, tmp_path):
    """Выпуск копии без core: запускать нечего, `systemctl start` несуществующей
    службы — лишняя ошибка в журнале и задержка."""
    r, calls = _blocks(script, tmp_path, core=False)
    assert "rc=0" in r.stdout, r.stdout + r.stderr
    assert calls == [f"bot_tool tools.restore_merge --apply-blocks {tmp_path}/merge.json"], calls


def test_a_failed_core_start_does_not_cancel_the_blocks(script, tmp_path):
    """core не поднялся — наложение всё равно пробуется (его отказ скажет
    вызывающему своё), а не отменяется молча."""
    r, calls = _blocks(script, tmp_path, core=True, start_rc=1)
    assert "rc=0" in r.stdout, r.stdout + r.stderr
    assert calls[-1].startswith("bot_tool tools.restore_merge --apply-blocks"), calls


# ── cmd_update: понижение до версии без core ─────────────────────────────────
FUNCS = ("locate_tgz", "compat_floor", "update_from", "tree_version", "version_lt", "cmd_update")


def _release(path: Path, log: Path, *, core: bool) -> None:
    new_sh = f'#!/bin/sh\necho "new-script $*" >> "{log}"\n'.encode()
    files = [("awg-bot/awgbot/__main__.py", b"", 0o644),
             ("awg-bot/awgbot/__version__.py", b'__version__ = "4.2.0"\n', 0o644),
             ("awg-bot/awg-bot.sh", new_sh, 0o755)]
    if core:
        files.append((f"awg-bot/{MARK}", b"# core\n", 0o644))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, raw, mode in files:
            ti = tarfile.TarInfo(name); ti.size = len(raw); ti.mode = mode
            tar.addfile(ti, io.BytesIO(raw))
    path.write_bytes(buf.getvalue())


def _update(script, tmp_path, *, core: bool) -> tuple[subprocess.CompletedProcess, list[str]]:
    inst = tmp_path / "opt"; (inst / "awgbot" / "core").mkdir(parents=True)
    (inst / "awgbot" / "__main__.py").write_text("# old\n", encoding="utf-8")
    (inst / MARK).write_text("# old core\n", encoding="utf-8")            # сейчас стоит версия с core
    (inst / "awg-bot.sh").write_text("old", encoding="utf-8")
    log = tmp_path / "calls"
    tgz = tmp_path / "awg-bot.tgz"
    _release(tgz, log, core=core)
    shim = tmp_path / "shim"; shim.mkdir()
    (shim / "mv").write_text('#!/bin/sh\nif [ "$1" = "-t" ]; then d="$2"; shift 2; exec /bin/mv "$@" "$d"; fi\n'
                             'exec /bin/mv "$@"\n', encoding="utf-8")
    (shim / "mv").chmod(0o755)
    # чей код лежит в каталоге установки в момент вызова: «core» — метка есть
    whose = f'[$([ -f "{inst}/{MARK}" ] && echo core || echo legacy)]'
    prog = "\n".join([
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path}/data"; ENV_FILE=/x; CONF_DIR=/x; SERVICE=awg-bot',
        f'AWG_UPDATE_KEEP=1; SELF_DIR="{tmp_path}"; CORE_MARK="{MARK}"',
        'log() { :; }; die() { echo "DIE $*" >&2; exit 1; }; warn() { echo "WARN $*" >&2; }',
        "require_root() { :; }; require_installed() { :; }; ensure_python() { :; }; chown() { :; }",
        "update_lock() { :; }; update_mark_clear() { :; }; update_guard_disarm() { :; }; note_installed_digest() { :; }",
        # таймера отката файервола прежней версии нет: `is-active` — «не активен», вопрос в журнал не идёт
        f'systemctl() {{ [[ "$1" == is-active ]] && return 3; echo "systemctl $*" >> "{log}"; }}',
        f'core_stop() {{ echo "core_stop {whose}" >> "{log}"; }}',
        f'core_state_to_legacy() {{ echo "core_state_to_legacy {whose}" >> "{log}"; }}',
        *(_extract_func(script, f) for f in FUNCS),
        f'cmd_update "{tgz}"',
    ])
    env = tmp_env(tmp_path)
    env["PATH"] = f"{shim}:{env['PATH']}"
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=env)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, calls


def test_a_downgrade_to_a_release_without_core_returns_its_state_before_the_new_script(script, tmp_path):
    r, calls = _update(script, tmp_path, core=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == ["systemctl stop awg-bot", "core_stop [core]", "core_state_to_legacy [legacy]",
                     "new-script __post_update 0"], \
        f"состояние core не возвращено в прежний вид между сменой кода и скриптом новой версии: {calls}"


def test_an_update_to_a_release_with_core_keeps_its_state(script, tmp_path):
    r, calls = _update(script, tmp_path, core=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "core_state_to_legacy [core]" not in calls and not any(c.startswith("core_state_to_legacy") for c in calls), \
        f"состояние core снято при обновлении на версию с core: {calls}"
    assert calls[-1] == "new-script __post_update 0", calls
