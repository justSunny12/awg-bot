"""Замок заданий службы хоста глазами установщика (awg-bot.sh `jobs_probe`, `install_gate`; install/lib/update.sh, updguard.sh,
rollback.sh, restore.sh) и уборка каталога службы хоста с архивом (`update_work_drop`).

Правило пары: служба хоста берёт `flock` на `jobs.lock` и потом читает отметку `update-running`; установщик пишет
отметку (`update_lock`) и потом пробует замок. Проба — `flock -n <файл> true`: 0 — заданий нет, 1 — идёт задание,
иной код — «не узнать» (отказ, не «свободно»); файла или `flock` нет — заданий нет. Занято — своя отметка снята,
отказ до остановки частей. Вход `reconfigure`, `uninstall` и сноса внешним установщиком —
test_install_gate_entries.py.

`flock` — подставной (на машине прогона его может не быть): замок установки на fd 9 он «берёт» (или нет —
`FLOCK9_RC`) и пишет взятие в свой журнал, пробу пишет в журнал вместе с тем, что лежит в отметке установщика в этот миг, и отвечает `FLOCK_RC`.

Цена ошибки: обновление или откат, начатые посреди задания службы хоста (развёртывание резолвера, смена ключей),
останавливали её на середине шага; отметка, снятая не своим процессом, или проба раньше отметки пропускали обе
стороны разом.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

import pytest

from awgbot.core.update import _res
from tests5.kit.shell import core_value, fake_cmd, flat, sh_func
from tests5.scripts.update import test_update_signature as sig
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SRC = flat()
GATE = ("update_lock", "update_mark_clear", "update_unlock", "jobs_probe")
# открыт ли fd 9 и лежит ли отметка установщика — в подоболочке: ошибка перенаправления у `exec` завершила бы оболочку
AT = ('_at() { local fd=closed mark=no; if ( exec 3>&9 ) 2>/dev/null; then fd=open; fi; '
      '[[ ! -e "$UPDATE_RUNNING" ]] || mark=yes; echo "$1 fd9=$fd mark=$mark" >> "$STEPS"; }')


class _Lock:
    """Каталог состояния службы хоста и подставной `flock`."""

    def __init__(self, tmp: Path, *, jobs_rc: int = 0, lock_rc: int = 0, lock_file: bool = True,
                 flock: bool = True) -> None:
        self.state = tmp / "state"
        self.state.mkdir(exist_ok=True)
        self.jobs = self.state / _res.JOBS_LOCK
        if lock_file:
            self.jobs.write_text("", encoding="utf-8")
        self.mark = self.state / _res.RUNNING
        self.log = tmp / "flock.log"
        self.bin = tmp / "bin"
        self.bin.mkdir(exist_ok=True)
        if flock:
            fake_cmd(self.bin / "flock", '#!/bin/sh\nfor a in "$@"; do last="$a"; done\n'
                     'if [ "$last" = 9 ]; then echo "$*" >> "$FLOCK_LOG.9"; exit "${FLOCK9_RC:-0}"; fi\n'
                     'printf "%s mark=%s\\n" "$*" "$(cat "$UPDATE_RUNNING" 2>/dev/null || echo none)" >> "$FLOCK_LOG"\n'
                     'exit "${FLOCK_RC:-0}"\n')
            self.path = f"{self.bin}:/usr/bin:/bin"
        else:
            # без flock вовсе: на Linux он есть в /usr/bin — путь только из нужных программ
            for name in ("mkdir", "rm", "cat", "sed", "date"):
                os.symlink(shutil.which(name), self.bin / name)
            self.path = str(self.bin)
        self.env = {"PATH": self.path, "FLOCK_LOG": str(self.log), "FLOCK_RC": str(jobs_rc),
                    "FLOCK9_RC": str(lock_rc), "UPDATE_ROOT_DIR": str(self.state), "UPDATE_RUNNING": str(self.mark),
                    "UPDATE_LOCK": str(self.state / "update-guard.lock"), "JOBS_LOCK": str(self.jobs),
                    "UPDATE_GUARD": str(self.state / "update-guard")}

    def probes(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def takes(self) -> list[str]:
        """Взятия замка установки (fd 9)."""
        nine = Path(f"{self.log}.9")
        return nine.read_text(encoding="utf-8").splitlines() if nine.exists() else []


BASH = shutil.which("bash") or "/bin/bash"          # путём: у прогона без flock в PATH только нужные программы


def _bash(prog: str, env: dict[str, str], stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, "-c", prog], capture_output=True, text=True, timeout=30, env=env,
                          input=stdin if stdin is not None else "")


# ── имя замка: реестр, скрипт и служба хоста называют один файл ────────────────

def test_the_script_the_registry_and_the_host_service_name_one_file():
    assert core_value("UPDATE_ROOT_DIR") == "$CORE_STATE_DIR"
    assert core_value("JOBS_LOCK") == f"$UPDATE_ROOT_DIR/{_res.JOBS_LOCK}"
    path = f"{core_value('CORE_STATE_DIR')}/{_res.JOBS_LOCK}"
    owners = tomllib.loads((ROOT / "awgbot" / "proto" / "owners.toml").read_text(encoding="utf-8"))
    entry = owners["file"][path]
    assert entry["owner"] == "core.update" and entry["reads"] == ["installer"]
    assert "writes" not in entry, "установщик замок заданий не пишет — только пробует"


# ── проба ─────────────────────────────────────────────────────────────────────

def _probe(tmp: Path, **kw) -> tuple[subprocess.CompletedProcess, _Lock]:
    lk = _Lock(tmp, **kw)
    prog = "\n".join(["set -euo pipefail", 'die() { echo "DIE $*" >&2; exit 1; }',
                      *(sh_func(SRC, n) for n in GATE), "UPDATE_LOCK_MINE=0",
                      "update_lock -n", 'echo "pid=$$"',
                      'jobs_probe "DUMMY" || { update_unlock; die "$JOBS_WHY"; }', 'echo free'])
    return _bash(prog, lk.env), lk


def test_a_free_lock_is_probed_after_the_own_mark_is_on_disk(tmp_path):
    r, lk = _probe(tmp_path, jobs_rc=0)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "free", r.stdout + r.stderr
    pid = r.stdout.splitlines()[0].removeprefix("pid=")
    assert lk.probes() == [f"-n {lk.jobs} true mark={pid}"], "проба не после своей отметки или не `-n … true`"
    assert lk.mark.read_text(encoding="utf-8").strip() == pid


def test_a_held_lock_refuses_and_takes_the_own_mark_away(tmp_path):
    r, lk = _probe(tmp_path, jobs_rc=1)
    assert r.returncode == 1 and "free" not in r.stdout, r.stdout + r.stderr
    pid = r.stdout.splitlines()[0].removeprefix("pid=")
    assert lk.probes() == [f"-n {lk.jobs} true mark={pid}"]
    assert not lk.mark.exists(), "отметка установщика пережила отказ"


def test_a_lock_not_probed_is_a_refusal_of_its_own_and_not_free(tmp_path):
    (tmp_path / "busy").mkdir(); (tmp_path / "odd").mkdir()
    busy, _ = _probe(tmp_path / "busy", jobs_rc=1)
    r, lk = _probe(tmp_path / "odd", jobs_rc=66)
    assert r.returncode == 1 and "free" not in r.stdout, r.stdout + r.stderr
    assert not lk.mark.exists()
    assert "66" in r.stderr and r.stderr != busy.stderr, "«не опрошен» не отличить от «идёт задание»"


def test_no_lock_file_is_free_and_the_probe_does_not_create_it(tmp_path):
    r, lk = _probe(tmp_path, jobs_rc=1, lock_file=False)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "free", r.stdout + r.stderr
    assert lk.probes() == [] and not lk.jobs.exists()


def test_no_flock_on_the_host_is_free(tmp_path):
    r, lk = _probe(tmp_path, flock=False)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "free", r.stdout + r.stderr
    assert lk.jobs.exists()


# ── update: отказ до остановки частей, отметка отказа первой половины агенту ───

@pytest.fixture
def work():
    """Каталог службы хоста в /tmp с архивом и подписью — как его заводит она (уборка — только оттуда)."""
    base = Path(tempfile.mkdtemp(dir="/tmp", prefix=_res.WORK_PREFIX))
    tgz = base / f"{_res.ARCHIVE_PREFIX}0011223344556677"
    try:
        yield base, tgz
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _update(tmp_path, monkeypatch, *, jobs_rc: int, work_tgz: Path | None = None):
    stage = sig.Stage(tmp_path)
    if work_tgz is not None:
        shutil.copy(stage.tgz, work_tgz)
        stage.tgz = work_tgz
    stage.sign(monkeypatch, archive=stage.tgz)
    if work_tgz is not None:
        shutil.copy(stage.sig, f"{work_tgz}{_res.SIG_SUFFIX}")
    (tmp_path / "data").mkdir(exist_ok=True)
    monkeypatch.setattr(sig, "FUNCS", (*GATE, *sig.FUNCS))
    lk = _Lock(tmp_path, jobs_rc=jobs_rc)
    early = tmp_path / "data" / "update-first-failed"
    env = {**lk.env, "PATH": f"{lk.bin}:{stage.logbin}:/usr/bin:/bin", "UPDATE_EARLY_FAIL": str(early)}
    if work_tgz is not None:
        env["AWG_UPDATE_CLEANUP"] = str(work_tgz)
    return stage, lk, early, stage.run(env=env)


def test_an_update_during_a_job_is_refused_before_the_stop(tmp_path, monkeypatch, work):
    base, tgz = work
    stage, lk, early, r = _update(tmp_path, monkeypatch, jobs_rc=1, work_tgz=tgz)
    stage.untouched(r)
    assert len(lk.probes()) == 1 and "mark=none" not in lk.probes()[0]
    assert not lk.mark.exists(), "отметка установщика пережила отказ"
    assert early.exists(), "отказ взявшего замок не оставил агенту отметки отказа первой половины"
    assert not base.exists(), "каталог службы хоста с архивом пережил отказ первой половины"


def test_an_update_without_a_job_goes_on_to_the_stop(tmp_path, monkeypatch):
    stage, lk, _, r = _update(tmp_path, monkeypatch, jobs_rc=0)
    assert stage.stopped(), r.stdout + r.stderr
    assert len(lk.probes()) == 1


# ── rollback ──────────────────────────────────────────────────────────────────

def _rollback(tmp: Path, *, jobs_rc: int, expired: bool = False,
              left: bool = False) -> tuple[subprocess.CompletedProcess, _Lock, list[str]]:
    lk = _Lock(tmp, jobs_rc=jobs_rc)
    prev = tmp / "prev-data"; prev.mkdir()
    (prev / "meta").write_text("PREV=5.0.0\n", encoding="utf-8")
    calls = tmp / "calls"
    steps = ("prev_data_drop", "venv_prune", "update_guard_timer_active", "update_guard_timer_stop", "parts_stop",
             "core_stop", "parts_down")
    prog = "\n".join([
        "set -euo pipefail", f'PREV_DATA="{prev}"; PREV_DATA_DAYS=30',
        'die() { echo "DIE $*" >&2; exit 1; }; warn() { :; }; log() { :; }; require_root() { :; }',
        f'J() {{ echo "$*" >> "{calls}"; }}',
        *(f"{n}() {{ J {n}; }}" for n in steps),
        "prev_data_get() { echo 5.0.0; }", f"prev_data_expired() {{ return {0 if expired else 1}; }}",
        "prev_data_source() { :; }", "prev_data_when() { echo DUMMY; }", "update_stdin_tty() { :; }",
        "prev_data_verify() { :; }", "tree_version() { echo 5.0.1; }", "prev_data_stages_gone() { :; }",
        "prev_data_stage() { J prev_data_stage; exit 7; }",
        # доводка после слова: план обновления, легший, пока набирали слово, не вернул прежний код
        ("prev_return_settle() { PR_LEFT=1; PR_VERSION=5.0.1; PR_PREV=5.0.0; }" if left
         else "prev_return_settle() { :; }"),
        f'PREV_RETURN="{tmp / "prev-return"}"', sh_func(SRC, "prev_return_left_refuse"),
        "prev_link_other() { return 1; }", "prev_link_after_words() { :; }",
        *(sh_func(SRC, n) for n in GATE), "UPDATE_LOCK_MINE=0",
        sh_func(SRC, "cmd_rollback"), "cmd_rollback"])
    r = _bash(prog, lk.env, stdin="rollback\n")
    return r, lk, calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []


def test_a_rollback_during_a_job_is_refused_before_anything_is_touched(tmp_path):
    r, lk, calls = _rollback(tmp_path, jobs_rc=1)
    assert r.returncode == 1 and calls == [], r.stdout + r.stderr + str(calls)
    assert len(lk.probes()) == 1 and not lk.mark.exists()


def test_a_rollback_without_a_job_goes_on(tmp_path):
    r, lk, calls = _rollback(tmp_path, jobs_rc=0)
    assert r.returncode == 7 and calls == ["prev_data_stage"], r.stdout + r.stderr + str(calls)


def test_a_rollback_refuses_after_the_word_over_a_plan_that_did_not_come_back(tmp_path):
    r, lk, calls = _rollback(tmp_path, jobs_rc=0, left=True)
    assert r.returncode == 1 and calls == [], r.stdout + r.stderr + str(calls)
    assert lk.probes() == [], "отказ — до пробы заданий и останова"


@pytest.mark.parametrize("jobs_rc", [1, 0])
def test_an_expired_snapshot_is_dropped_without_probing_the_jobs(tmp_path, jobs_rc):
    # ветка частей не останавливает — как `--forget` и уборка снимков, она задание не прерывает
    r, lk, calls = _rollback(tmp_path, jobs_rc=jobs_rc, expired=True)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "prev_data_drop" in calls and lk.probes() == [], calls
    assert not lk.mark.exists()


# ── каталог службы хоста с архивом — прочь на каждом выходе установщика ────────

def test_the_trap_after_the_stop_takes_the_work_folder_away(work):
    base, tgz = work
    tgz.write_bytes(b"DUMMY archive"); Path(f"{tgz}.sig").write_bytes(b"DUMMY")
    prog = "\n".join([
        'SERVICE=awg-bot; UPDATE_PREV=""; UPDATE_TMP=""',
        'warn() { :; }; systemctl() { :; }; restore_prev_code() { :; }; update_mark_clear() { :; }; parts_start() { :; }',
        sh_func(SRC, "update_work_drop"), sh_func(SRC, "update_rescue"), "trap update_rescue EXIT", "exit 3"])
    r = _bash(prog, {"PATH": "/usr/bin:/bin", "AWG_UPDATE_CLEANUP": str(tgz)})
    assert r.returncode == 3, r.stdout + r.stderr
    assert not base.exists()


def test_a_finished_update_takes_the_work_folder_away(tmp_path, work):
    base, tgz = work
    tgz.write_bytes(b"DUMMY archive"); Path(f"{tgz}.sig").write_bytes(b"DUMMY")
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    r = host.run("__post_update", "0", env={"AWG_UPDATE_CLEANUP": str(tgz)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert not base.exists()


def test_an_update_that_wipes_the_data_takes_the_work_folder_away_too(tmp_path, work):
    base, tgz = work
    tgz.write_bytes(b"DUMMY archive"); Path(f"{tgz}.sig").write_bytes(b"DUMMY")
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    r = host.run("__post_update", "1", env={"AWG_UPDATE_CLEANUP": str(tgz)})
    assert r.returncode == 1, r.stdout + r.stderr       # итог удаления данных — отказ «запусти reconfigure»
    assert not base.exists()


def test_a_folder_not_of_the_host_service_or_a_link_is_left(tmp_path):
    other = Path(tempfile.mkdtemp(dir="/tmp", prefix="awgt-work-"))
    target = Path(tempfile.mkdtemp(dir="/tmp", prefix="awgt-target-"))
    link = Path(f"/tmp/{_res.WORK_PREFIX}awgtlink{os.getpid()}")
    try:
        link.symlink_to(target)
        for folder in (other, link):
            (target / "keep").write_text("DUMMY", encoding="utf-8")
            (other / "keep").write_text("DUMMY", encoding="utf-8")
            prog = "\n".join([sh_func(SRC, "update_work_drop"), "update_work_drop"])
            r = _bash(prog, {"PATH": "/usr/bin:/bin", "AWG_UPDATE_CLEANUP": f"{folder}/{_res.ARCHIVE_PREFIX}1"})
            assert r.returncode == 0, r.stderr
            assert link.is_symlink() and (target / "keep").exists() and (other / "keep").exists()
    finally:
        link.unlink(missing_ok=True)
        shutil.rmtree(other, ignore_errors=True)
        shutil.rmtree(target, ignore_errors=True)
