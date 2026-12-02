"""Замок заданий службы хоста глазами установщика (awg-bot.sh `jobs_probe`, `install_gate`; install/lib/update.sh,
rollback.sh, restore.sh) и уборка каталога службы хоста с архивом (`update_work_drop`).

Правило пары: служба хоста берёт `flock` на `jobs.lock` и потом читает отметку `update-running`; установщик пишет
отметку (`update_lock`) и потом пробует замок. Проба — `flock -n <файл> true`: 0 — заданий нет, 1 — идёт задание,
иной код — «не узнать» (отказ, не «свободно»); файла или `flock` нет — заданий нет. Занято — своя отметка снята,
отказ до остановки частей. `reconfigure` и `uninstall` берут замок установки первыми, при взведённом стороже
отказывают; `reconfigure` отпускает замок до первого шага, который зовёт агента.

`flock` — подставной (на машине прогона его может не быть): замок установки на fd 9 он «берёт» (или нет —
`FLOCK9_RC`), пробу пишет в журнал вместе с тем, что лежит в отметке установщика в этот миг, и отвечает `FLOCK_RC`.

Цена ошибки: обновление или откат, начатые посреди задания службы хоста (развёртывание резолвера, смена ключей),
останавливали её на середине шага; отметка, снятая не своим процессом, или проба раньше отметки пропускали обе
стороны разом.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path

import pytest

from awgbot.core.update import _res
from tests5.kit.shell import core_value, etc_globals, fake_cmd, flat, put_core_env, sh_func
from tests5.scripts._parts import CLI, _func, _Host
from tests5.scripts.restore._stand import Stand
from tests5.scripts.update import test_update_signature as sig
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SRC = flat()
GATE = ("update_lock", "update_mark_clear", "update_unlock", "jobs_probe")
GUARD = ("yaml_get", "update_guard_window", "guard_get", "minutes_ru", "update_guard_left", "install_gate")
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
                     'if [ "$last" = 9 ]; then exit "${FLOCK9_RC:-0}"; fi\n'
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

def _rollback(tmp: Path, *, jobs_rc: int, expired: bool = False) -> tuple[subprocess.CompletedProcess, _Lock, list[str]]:
    lk = _Lock(tmp, jobs_rc=jobs_rc)
    prev = tmp / "prev-data"; prev.mkdir()
    (prev / "meta").write_text("PREV=5.0.0\n", encoding="utf-8")
    calls = tmp / "calls"
    steps = ("prev_data_drop", "venv_prune", "update_guard_disarm", "parts_stop", "core_stop", "parts_down")
    prog = "\n".join([
        "set -euo pipefail", f'PREV_DATA="{prev}"; PREV_DATA_DAYS=30',
        'die() { echo "DIE $*" >&2; exit 1; }; warn() { :; }; log() { :; }; require_root() { :; }',
        f'J() {{ echo "$*" >> "{calls}"; }}',
        *(f"{n}() {{ J {n}; }}" for n in steps),
        "prev_data_get() { echo 5.0.0; }", f"prev_data_expired() {{ return {0 if expired else 1}; }}",
        "prev_data_source() { :; }", "prev_data_when() { echo DUMMY; }", "update_stdin_tty() { :; }",
        "prev_data_verify() { :; }", "tree_version() { echo 5.0.1; }",
        "prev_data_stage() { J prev_data_stage; exit 7; }",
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


@pytest.mark.parametrize("jobs_rc, dropped", [(1, False), (0, True)])
def test_an_expired_snapshot_is_dropped_only_without_a_job(tmp_path, jobs_rc, dropped):
    r, lk, calls = _rollback(tmp_path, jobs_rc=jobs_rc, expired=True)
    assert r.returncode == 1, r.stdout + r.stderr
    assert ("prev_data_drop" in calls) is dropped, calls
    assert not lk.mark.exists()


# ── reconfigure ───────────────────────────────────────────────────────────────

def _reconf(tmp: Path, *args: str, jobs_rc: int = 0, lock_rc: int = 0, guard: bool = False):
    lk = _Lock(tmp, jobs_rc=jobs_rc, lock_rc=lock_rc)
    inst = tmp / "opt"
    (inst / "awgbot").mkdir(parents=True)
    (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    py = inst / "venv" / "bin" / "python"; py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8"); py.chmod(0o755)
    (inst / ".venvs" / "venv-5.0.0").mkdir(parents=True)
    (inst / ".venvs" / ".prev").write_text("venv-5.0.0\n", encoding="utf-8")
    put_core_env(tmp / "etc", "server")
    if guard:
        (lk.state / "update-guard").write_text(f"VERSION=5.0.1\nPREV=5.0.0\nAT={int(time.time()) - 120}\n",
                                               encoding="utf-8")
    log = tmp / "steps.log"
    logged = ("parts_users", "parts_dirs", "seed_conf", "core_env_seed", "configure_topology", "agent_up",
              "systemctl", "bot_step", "tty_here")
    prog = "\n".join([
        "set -euo pipefail", f'STEPS="{log}"', AT,
        f'INSTALL_DIR="{inst}"; {etc_globals(tmp, etc=tmp / "etc")}',
        f'DATA_DIR="{tmp / "data"}"; SERVICE=awg-bot; CORE_SERVICE=awg-core; GW_JOIN=""; CORE_ENV_CHANGED=0; ADVANCED=0',
        'die() { echo "DIE $*" >&2; exit 1; }; ok() { :; }; warn() { :; }; log() { :; }; require_root() { :; }',
        *(f'{n}() {{ _at {n}; }}' for n in logged),
        *(sh_func(SRC, n) for n in (*GATE, *GUARD, "core_get", "install_role", "is_gateway_role",
                                     "require_installed", "cmd_reconfigure")),
        "UPDATE_LOCK_MINE=0", "cmd_reconfigure " + " ".join(args)])
    r = _bash(prog, lk.env)
    return r, lk, (log.read_text(encoding="utf-8").splitlines() if log.exists() else []), inst


def test_a_reconfigure_lets_the_lock_go_before_the_agent(tmp_path):
    r, lk, steps, _ = _reconf(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "configure_topology fd9=open mark=yes" in steps, steps
    assert steps[-1] == "agent_up fd9=closed mark=no", steps
    assert not lk.mark.exists()


def test_the_token_step_runs_without_the_lock(tmp_path):
    r, lk, steps, _ = _reconf(tmp_path, "--bot")
    assert r.returncode == 0, r.stdout + r.stderr
    assert steps[-1] == "bot_step fd9=closed mark=no", steps


@pytest.mark.parametrize("busy", ["update", "job"])
def test_a_reconfigure_under_a_busy_lock_is_refused_before_any_step(tmp_path, busy):
    r, lk, steps, _ = _reconf(tmp_path, **({"lock_rc": 1} if busy == "update" else {"jobs_rc": 1}))
    assert r.returncode == 1 and steps == [], r.stdout + r.stderr + str(steps)
    assert not lk.mark.exists()


def test_a_reconfigure_under_the_guard_is_refused_and_the_old_env_stays(tmp_path):
    r, lk, steps, inst = _reconf(tmp_path, guard=True)
    assert r.returncode == 1 and steps == [], r.stdout + r.stderr + str(steps)
    assert (inst / ".venvs" / ".prev").read_text(encoding="utf-8") == "venv-5.0.0\n"
    assert (inst / ".venvs" / "venv-5.0.0").is_dir()
    assert not lk.mark.exists() and lk.probes() == []


def test_every_agent_step_of_a_reconfigure_follows_the_unlock():
    body = _func(CLI, "cmd_reconfigure").splitlines()
    calls = [i for i, line in enumerate(body)
             if line.strip().startswith(("agent_up", "bot_step ||"))]
    assert len(calls) == 6, calls
    for i in calls:
        # первый шаг ветки, зовущий агента, — сразу после отпуска замка; шаг токена после запуска агента — уже без него
        after_agent = any(line.strip().startswith("agent_up") for line in body[i - 10:i])
        assert after_agent or "update_unlock" in (body[i - 1].strip(), body[i - 2].strip()), body[i]
    assert body.index("    install_gate") < min(calls)


@pytest.mark.parametrize("at_ago, left", [(120, 8), (0, 10), (3600, 1), (None, 10)])
def test_the_guard_is_said_to_decide_in_what_is_left_of_its_window(tmp_path, at_ago, left):
    guard = tmp_path / "update-guard"
    guard.write_text("VERSION=5.0.1\n" + (f"AT={int(time.time()) - at_ago}\n" if at_ago is not None else ""),
                     encoding="utf-8")
    prog = "\n".join([f'UPDATE_GUARD="{guard}"; AGENT_CONF="{tmp_path}/agent"', "UPDATE_GUARD_MIN_DEF=10",
                      "UPDATE_GUARD_BOOT_MIN_DEF=5", "warn() { :; }",
                      *(sh_func(SRC, n) for n in ("yaml_get", "update_guard_window", "guard_get", "update_guard_left")),
                      "update_guard_left"])
    r = _bash(prog, {"PATH": "/usr/bin:/bin"})
    assert r.stdout.strip() == str(left), r.stdout + r.stderr


# ── uninstall ─────────────────────────────────────────────────────────────────

def _uninstall(tmp: Path, *, jobs_rc: int = 0, lock_rc: int = 0, guard: bool = False):
    h = _Host(tmp)
    lk = _Lock(tmp, jobs_rc=jobs_rc, lock_rc=lock_rc)
    if guard:
        (lk.state / "update-guard").write_text("VERSION=5.0.1\n", encoding="utf-8")
    prog = "\n".join(["set -uo pipefail", h.stubs(), 'die() { echo "DIE $*" >&2; exit 1; }', "require_root() { :; }",
                      'confirm() { _j confirm; return 1; }', f'AGENT_CONF="{tmp}/agent"',
                      *(sh_func(SRC, n) for n in (*GATE, *GUARD)), "UPDATE_LOCK_MINE=0",
                      _func(CLI, "cmd_uninstall"), "cmd_uninstall"])
    r = _bash(prog, lk.env)
    return r, [c for c in h.calls() if not c.startswith("rm ")]


@pytest.mark.parametrize("how", ["update", "job", "guard"])
def test_an_uninstall_under_a_busy_lock_or_the_guard_is_refused_before_any_unit_is_touched(tmp_path, how):
    r, calls = _uninstall(tmp_path, lock_rc=int(how == "update"), jobs_rc=int(how == "job"), guard=how == "guard")
    assert r.returncode == 1 and calls == [], r.stdout + r.stderr + str(calls)


def test_an_uninstall_without_a_job_reaches_the_question(tmp_path):
    r, calls = _uninstall(tmp_path)
    assert r.returncode == 0 and calls == ["confirm"], r.stdout + r.stderr + str(calls)


# ── сценарий восстановления ───────────────────────────────────────────────────

@pytest.mark.parametrize("rc", [1, 66])
def test_a_restore_during_a_job_is_installing_and_the_parts_are_left_alone(tmp_path, rc):
    st = Stand(tmp_path)
    (tmp_path / "lk").mkdir()
    lk = _Lock(tmp_path / "lk", jobs_rc=rc)
    extra = f'JOBS_LOCK="{lk.jobs}"; flock() {{ echo "flock $*" >> "$T/log"; return {rc}; }}'
    assert st.run(extra=extra).returncode == 1
    assert st.marker("restore-failed.json")["code"] == "installing"
    assert [c for c in st.calls if c.startswith("flock")] == [f"flock -n {lk.jobs} true"], st.calls
    assert not [c for c in st.calls if c.startswith("systemctl")], st.calls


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
