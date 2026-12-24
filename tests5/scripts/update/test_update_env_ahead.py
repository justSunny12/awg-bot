"""Окружение Python и байт-код новой поставки — до останова частей (install/lib/updenv.sh, build_venv).

Первая половина `update` собирает окружение по перечню поставки рядом с рабочим и компилирует байт-код её
интерпретатором, пока части работают; вторая берёт готовое, только если отметка перечня и Python сходятся
с её кодом, иначе собирает сама. Скрипт — настоящий (`_Box`: копия awg-bot.sh во временном каталоге), сборка
окружения — подставная (`venv_build_next`: каталог с интерпретатором-заглушкой и настоящей отметкой);
вторая половина и байт-код — настоящие функции, байт-код компилирует настоящий Python.

Цена ошибки: сборка во второй половине — простой частей на всё время pip (четыре минуты при молчащем
PyPI), а её отказ уже после того, как ушёл прежний снимок данных, отнимал `rollback`; окружение, которое
вторая половина взяла по чужой отметке, несло бы библиотеки не той поставки; байт-код, который не сходится
с исходником, — чужой код под видом своего.
"""
from __future__ import annotations

import hashlib
import marshal
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.proto import hello
from tests5.kit.shell import flat, sh_func
from tests5.scripts.update.test_review_fixes_update_run import _Box, _exe

pytestmark = pytest.mark.unit

SRC = flat()
LOCK = "DUMMY==1 --hash=sha256:DUMMY\n"

# интерпретатор окружения: версия — из файла ver рядом (нет — 3.12), компиляция — строкой в журнал
# (файл NOCOMPILE — отказ), -m venv и -m pip — для настоящей venv_build_next
_PY = r'''#!/bin/sh
case "$1 $2" in
    "-m venv") mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; echo "venv $3" >> "{log}"; exit 0 ;;
    "-m pip") echo "pip $(dirname "$(dirname "$0")")" >> "{log}"; exit 0 ;;
    "-I -m") echo "compile $0 $*" >> "{log}"; [ ! -e "{nocompile}" ] || {{ echo "DUMMY: compile refused" >&2; exit 1; }}; exit 0 ;;
esac
if [ "$1" = "-c" ]; then cat "$(dirname "$0")/ver" 2>/dev/null || echo "(3, 12)"; exit 0; fi
exit 2
'''


class _Ahead(_Box):
    """`_Box` с интерпретатором-заглушкой и сборкой, которая кладёт каталог с отметкой перечня КОДА."""

    def __init__(self, tmp: Path):
        super().__init__(tmp)
        self.fail, self.nocompile = tmp / "fail-venv", tmp / "nocompile"
        self.py = tmp / "py"
        _exe(self.py, _PY.format(log=self.calls, nocompile=self.nocompile))
        self.hook(f'ensure_python() {{ PYBIN="{self.py}"; }}\n'
                  'venv_build_next() { local code="${1:-$INSTALL_DIR}"; '
                  'VENV_NEXT="${2:-$INSTALL_DIR/.venvs/v$RANDOM$$}"; VENV_WHY=""; '
                  'echo "venv_build_next ${1:-}" >> "$CALLS"; '
                  f'if [ -e "{self.fail}" ]; then VENV_WHY="ERROR: No matching distribution found for DUMMY==1"; return 1; fi; '
                  f'mkdir -p "$VENV_NEXT/bin"; cp "{self.py}" "$VENV_NEXT/bin/python"; '
                  'venv_mark "$VENV_NEXT" "$(sha256sum < "$code/requirements.lock" | awk \'{print $1}\')"; }')

    def hook(self, text: str) -> None:
        with (self.tmp / "hook.sh").open("a", encoding="utf-8") as f:
            f.write(text + "\n")

    def envs(self) -> list[str]:
        """Каталог окружений без записи о прежнем (.prev): запись готового (.ahead) — видна."""
        return sorted(n for n in os.listdir(self.inst / ".venvs") if n != ".prev")


@pytest.fixture()
def box(tmp_path):
    return _Ahead(tmp_path)


def test_the_environment_and_the_bytecode_are_ready_before_the_parts_stop(box):
    r = box.update("3.4.1", "new")
    log = box.log()
    builds = [c for c in log if c.startswith("venv_build_next")]
    assert len(builds) == 1 and builds[0] != "venv_build_next ", f"вторая половина собирала сама: {log}"
    compile_ = next(i for i, c in enumerate(log) if c.startswith("compile "))
    assert log.index(builds[0]) < compile_ < log.index("systemctl stop awg-bot"), log
    env = box.venv()
    assert log[compile_].startswith(f"compile {env}/bin/python -I -m compileall "), "байт-код — не интерпретатором частей"
    assert "--invalidation-mode checked-hash" in log[compile_] and f"-d {box.inst}/awgbot " in log[compile_], log[compile_]
    assert env != box.env_a.resolve() and (env / ".lock-sha256").read_text(encoding="utf-8").split()[1] == str(env)
    assert "окружение Python собрано до останова частей" in r.stdout + r.stderr
    assert not (box.inst / ".venvs" / ".ahead").exists()
    assert (box.inst / ".venvs" / ".prev").read_text(encoding="utf-8").strip() == str(box.env_a.resolve()), "откату некуда"
    box.alive("3.4.1")
    assert box.envs() == [env.name]


def test_a_failed_build_stops_nothing_and_leaves_the_old_snapshot(box):
    """PyPI молчит: отказ прежними словами до плана возврата — части стоят, код и ссылка venv прежние,
    снимок данных прошлого обновления цел, недособранного нет."""
    snap = box.inst / ".prev-data"; (snap / "code").mkdir(parents=True)
    (snap / "meta").write_text("PREV=3.3.9\nVERSION=3.4.0\nAT=1\nDONE=2\n", encoding="utf-8")
    box.fail.write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.1", "new")))
    assert r.returncode != 0
    assert ("окружение Python не собралось: ERROR: No matching distribution found for DUMMY==1 — рабочее не тронуто"
            in r.stderr), r.stderr
    log = box.log()
    assert not [c for c in log if c.startswith("systemctl stop")] and not [c for c in log if c.startswith("kernel")], log
    assert box.whose() == "old" and box.venv() == box.env_a.resolve()
    assert (snap / "meta").read_text(encoding="utf-8").startswith("PREV=3.3.9") and (snap / "code").is_dir()
    assert box.envs() == ["A"] and not (box.inst / ".prev-code").exists()


def test_an_environment_left_by_a_later_refusal_goes(box):
    """Окружение собрано, а первая половина отказала дальше (программ правил хоста нет): каталог и запись — прочь."""
    box.hook('ensure_fw_tools() { die "DUMMY: no fw tools"; }')
    r = box.run("update", str(box.tgz("3.4.1", "new")))
    assert r.returncode != 0 and "DUMMY: no fw tools" in r.stderr, r.stderr
    assert any(c.startswith("venv_build_next /") for c in box.log())
    assert box.envs() == ["A"] and box.venv() == box.env_a.resolve()


def test_a_rerun_after_a_kill_in_the_first_half_takes_away_the_leftover(box):
    """Убит сразу после сборки (питание, kill -9) — возврата нет, остаток с записью; следующий запуск его снимает."""
    hook = box.tmp / "hook.sh"
    was = hook.read_text(encoding="utf-8")
    box.hook('ensure_resolver_sets() { kill -9 $$; }')
    r = box.run("update", str(box.tgz("3.4.1", "new")))
    assert r.returncode == -9, r.stdout + r.stderr
    left = (box.inst / ".venvs" / ".ahead").read_text(encoding="utf-8").strip()
    assert Path(left).is_dir() and box.whose() == "old"
    hook.write_text(was, encoding="utf-8")
    box.update("3.4.1", "new")
    assert not Path(left).exists() and box.whose() == "new"


def test_a_refused_compile_does_not_stop_the_update(box):
    box.nocompile.write_text("", encoding="utf-8")
    r = box.update("3.4.1", "new")
    warns = [ln for ln in r.stderr.splitlines() if "DUMMY: compile refused" in ln]
    assert len(warns) == 1 and box.whose() == "new", r.stderr


# ── вторая половина: готовое — только своё ───────────────────────────────────

class _Half:
    """Вторая половина без первой: настоящие build_venv, venv_build_next и уборка, интерпретатор — заглушка."""

    def __init__(self, tmp: Path):
        self.inst = tmp.resolve() / "opt"; self.inst.mkdir()
        self.log, nocompile = tmp / "calls.log", tmp / "nocompile"
        self.body = _PY.format(log=self.log, nocompile=nocompile)
        (self.inst / "requirements.lock").write_text(LOCK, encoding="utf-8")
        self.sha = hashlib.sha256(LOCK.encode()).hexdigest()
        self.python(self.inst / "sys-python")
        self.old = self.env("A")
        (self.inst / "venv").symlink_to(self.old)

    def python(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        _exe(path, self.body)

    def env(self, name: str, mark: str | None = None) -> Path:
        d = self.inst / ".venvs" / name
        self.python(d / "bin" / "python")
        if mark is not None:
            (d / ".lock-sha256").write_text(mark + "\n", encoding="utf-8")
        return d

    def run(self, ready: Path | None) -> subprocess.CompletedProcess:
        funcs = ("venv_build_next", "venv_mark", "venv_switch", "venv_path_ok", "build_venv", "venv_ready_take",
                 "venv_ahead_drop", "venv_held", "code_bytecode")
        prog = "\n".join([
            "set -euo pipefail", f'INSTALL_DIR="{self.inst}"; PYBIN="$INSTALL_DIR/sys-python"',
            'log() { echo "LOG $*"; }; warn() { echo "WARN $*"; }; die() { echo "DIE $*"; exit 1; }',
            "hold_get() { :; }; prev_data_get() { :; }", *(sh_func(SRC, n) for n in funcs), "build_venv"])
        env = {"PATH": "/usr/bin:/bin:/sbin", "AWG_IN_UPDATE": "1"}
        if ready is not None:
            env["AWG_UPDATE_VENV"] = str(ready)
            (self.inst / ".venvs" / ".ahead").write_text(f"{ready}\n", encoding="utf-8")
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=env)

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def venv(self) -> Path:
        return (self.inst / "venv").resolve()


@pytest.fixture()
def half(tmp_path):
    return _Half(tmp_path)


def test_a_ready_environment_of_this_list_is_taken_without_pip(half):
    ready = half.env("R", f"{half.sha} {half.inst / '.venvs' / 'R'}")
    r = half.run(ready)
    assert r.returncode == 0, r.stdout + r.stderr
    assert half.calls() == [] and half.venv() == ready, "готовое не взято"
    assert (half.inst / ".venvs" / ".prev").read_text(encoding="utf-8").strip() == str(half.old)
    assert not (half.inst / ".venvs" / ".ahead").exists()


@pytest.mark.parametrize("how", ["other-list", "other-folder", "other-python", "no-mark", "gone"])
def test_a_foreign_ready_environment_is_not_taken_and_goes(half, how):
    """Отметка другого перечня, отметка другого каталога (копия окружения с ней), другой X.Y интерпретатора,
    отметки нет, каталога нет — вторая половина собирает с нуля, а не взятое убирает."""
    mark = {"other-list": f"{'0' * 64} {half.inst / '.venvs' / 'R'}",
            "other-folder": f"{half.sha} {half.inst / '.venvs' / 'B'}"}.get(how, f"{half.sha} {half.inst / '.venvs' / 'R'}")
    ready = half.env("R", None if how == "no-mark" else mark)
    if how == "other-python":
        (ready / "bin" / "ver").write_text("(3, 11)", encoding="utf-8")
    if how == "gone":
        shutil.rmtree(ready)
    r = half.run(ready)
    assert r.returncode == 0, r.stdout + r.stderr
    new = half.venv()
    assert new not in (ready, half.old) and half.calls()[:2] == [f"venv {new}", f"pip {new}"], half.calls()
    assert not ready.exists() and not (half.inst / ".venvs" / ".ahead").exists()


def test_without_a_ready_environment_the_second_half_builds_it(half):
    r = half.run(None)
    assert r.returncode == 0, r.stdout + r.stderr
    new = half.venv()
    assert new != half.old and half.calls()[:2] == [f"venv {new}", f"pip {new}"]
    assert not [c for c in half.calls() if c.startswith("compile ")], "под остановленными частями — без компиляции"


def test_the_working_environment_is_never_taken_or_dropped(half):
    """Путь готового — рабочее окружение (запись тоже на него): не берётся и не убирается."""
    (half.old / ".lock-sha256").write_text(f"{half.sha} {half.old}\n", encoding="utf-8")
    r = half.run(half.old)
    assert r.returncode == 0, r.stdout + r.stderr
    assert half.old.is_dir() and half.venv() not in (half.old, half.inst / ".venvs" / "R")


# ── байт-код настоящим Python ────────────────────────────────────────────────

_MOD = "def f():\n    return 'AAAA'\n"


def _bytecode(tmp: Path, py: str = sys.executable) -> tuple[Path, Path, subprocess.CompletedProcess]:
    """Поставка в src компилируется под umask 077 с путём установки inst; затем раскладывается в inst."""
    tmp = tmp.resolve()
    src, inst = tmp / "src", tmp / "inst"
    (src / "awgbot" / "sub").mkdir(parents=True)
    (src / "awgbot" / "__init__.py").write_text("", encoding="utf-8")
    (src / "awgbot" / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (src / "awgbot" / "sub" / "mod.py").write_text(_MOD, encoding="utf-8")
    (src / "awgbot" / "wire.toml").write_text("x = 1\n", encoding="utf-8")
    for f in (src / "awgbot").rglob("*"):
        f.chmod(0o755 if f.is_dir() else 0o644)                  # режим кода поставки
    prog = "\n".join(["set -euo pipefail", "umask 077", f'INSTALL_DIR="{inst}"', 'warn() { echo "WARN $*"; }',
                      sh_func(SRC, "code_bytecode"), f'code_bytecode "{src}" "{py}"', "echo rc=$?"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin"})
    return src, inst, r


def _imported(inst: Path) -> str:
    """Вывод -v импорта модуля из каталога установки, без записи байт-кода (как у агента и бота)."""
    code = f"import sys; sys.path.insert(0, {str(inst)!r}); import awgbot.sub.mod as m; print('F=' + m.f())"
    r = subprocess.run([sys.executable, "-I", "-B", "-v", "-c", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout + r.stderr


def _pyc(root: Path) -> Path:
    return root / "awgbot" / "sub" / "__pycache__" / f"mod.{sys.implementation.cache_tag}.pyc"


def test_the_bytecode_holds_after_the_layout_with_the_install_path_and_the_code_modes(tmp_path):
    src, inst, r = _bytecode(tmp_path)
    assert r.stdout.strip() == "rc=0", r.stdout + r.stderr
    raw = _pyc(src).read_bytes()
    assert int.from_bytes(raw[4:8], "little") == 3, "проверка не по хешу исходника"
    assert marshal.loads(raw[16:]).co_filename == str(inst / "awgbot" / "sub" / "mod.py"), "в трассировке — не путь установки"
    assert _pyc(src).stat().st_mode & 0o777 == 0o644 and _pyc(src).parent.stat().st_mode & 0o777 == 0o755
    subprocess.run(["cp", "-a", str(src), str(inst)], check=True)
    os.utime(inst / "awgbot" / "sub" / "mod.py", (1, 1))         # время правки после раскладки — любое
    out = _imported(inst)
    assert f"code object from '{_pyc(inst)}'" in out and "F=AAAA" in out, out


def test_a_source_of_another_version_does_not_take_the_bytecode(tmp_path):
    """Исходник той же длины и того же времени правки, а текст другой: .pyc не принят, идёт новый текст."""
    src, inst, r = _bytecode(tmp_path)
    assert r.stdout.strip() == "rc=0", r.stdout + r.stderr
    subprocess.run(["cp", "-a", str(src), str(inst)], check=True)
    mod = inst / "awgbot" / "sub" / "mod.py"
    st = mod.stat()
    mod.write_text(_MOD.replace("AAAA", "BBBB"), encoding="utf-8")
    os.utime(mod, ns=(st.st_atime_ns, st.st_mtime_ns))
    out = _imported(inst)
    assert f"code object from '{_pyc(inst)}'" not in out and "F=BBBB" in out, out


def test_the_fingerprint_of_the_release_does_not_see_the_bytecode(tmp_path):
    src = (tmp_path / "src").resolve()
    shutil.copytree(Path(__file__).resolve().parents[3] / "awgbot" / "proto", src / "awgbot" / "proto",
                    ignore=shutil.ignore_patterns("__pycache__"))
    before = hello.fingerprint.__wrapped__(src / "awgbot")
    prog = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{tmp_path}/inst"', 'warn() { echo "WARN $*"; }',
                      sh_func(SRC, "code_bytecode"), f'code_bytecode "{src}" "{sys.executable}"'])
    subprocess.run(["bash", "-c", prog], check=True, timeout=60, env={"PATH": "/usr/bin:/bin"})
    assert list((src / "awgbot" / "proto").rglob("*.pyc")), "байт-код не лёг"
    assert hello.fingerprint.__wrapped__(src / "awgbot") == before


def test_a_failed_compile_is_a_warning_not_a_refusal(tmp_path):
    bad = tmp_path / "bad-python"
    _exe(bad, '#!/bin/sh\necho "DUMMY: first"; echo "DUMMY: last" >&2; exit 1\n')
    _, _, r = _bytecode(tmp_path, str(bad))
    lines = r.stdout.splitlines()
    assert lines[-1] == "rc=0" and len(lines) == 2 and lines[0].startswith("WARN ") and "DUMMY: last" in lines[0], r.stdout
