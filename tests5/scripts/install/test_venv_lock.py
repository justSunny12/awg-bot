"""Окружение Python собирается по перечню библиотек поставки (requirements.lock).

Функции окружения — из настоящего awg-bot.sh; интерпретатор — заглушка: `-m venv` заводит каталог
с собой же внутри, `-m pip` пишет свои аргументы в журнал (или отказывает выводом из файла FAIL),
`-c` отвечает версией из файла `ver` рядом с собой, без него — (3, 12)."""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat, sh_func

SRC = flat()
LOCK = "x==1 \\\n    --hash=sha256:DUMMY\n"
PIP = "install --quiet --no-cache-dir --timeout 10 --retries 1 --require-hashes --only-binary=:all: -r {lock}"

_PYTHON = r'''#!/bin/bash
if [[ "$1 $2" == "-m venv" ]]; then mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; echo "venv $3" >> "{log}"; exit 0; fi
if [[ "$1 $2" == "-m pip" ]]; then
    if [[ -f "{fail}" ]]; then cat "{fail}" >&2; exit 1; fi
    shift 2; echo "pip $(dirname "$(dirname "$0")") $*" >> "{log}"; mkdir -p "$(dirname "$0")/../lib/pkg"; exit 0
fi
if [[ "$1" == "-c" ]]; then cat "$(dirname "$0")/ver" 2>/dev/null || echo "(3, 12)"; exit 0; fi
exit 2
'''


class _Host:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.inst = tmp / "opt"; self.inst.mkdir()
        self.log, self.fail = tmp / "calls.log", tmp / "fail"
        self.lock = self.inst / "requirements.lock"; self.lock.write_text(LOCK, encoding="utf-8")
        self.sha = hashlib.sha256(LOCK.encode()).hexdigest()
        self.python(self.inst / "sys-python")
        self.old = self.inst / ".venvs" / "A"
        self.python(self.old / "bin" / "python")
        (self.old / "kept").write_text("old", encoding="utf-8")
        (self.inst / "venv").symlink_to(self.old)

    def python(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_PYTHON.replace("{log}", str(self.log)).replace("{fail}", str(self.fail)), encoding="utf-8")
        path.chmod(0o755)

    def run(self, body: str = "build_venv") -> subprocess.CompletedProcess:
        prog = "\n".join([
            "set -euo pipefail", f'INSTALL_DIR="{self.inst}"; PYBIN="$INSTALL_DIR/sys-python"',
            'log() { :; }; warn() { :; }; die() { echo "DIE $*"; exit 1; }',
            *(sh_func(SRC, n) for n in ("venv_build_next", "venv_mark", "venv_switch", "build_venv")), body])
        # sha256sum: /usr/bin у Linux, /sbin у macOS
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                              env={"PATH": "/usr/bin:/bin:/sbin", "AWG_IN_UPDATE": "1"})

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def envs(self) -> list[Path]:
        return sorted(d for d in (self.inst / ".venvs").iterdir() if d.is_dir())


@pytest.fixture
def host(tmp_path: Path) -> _Host:
    return _Host(tmp_path)


@pytest.mark.parametrize("old", ["no-mark", "other-mark", "other-python", "copied-mark"])
def test_a_new_list_gets_a_clean_environment_and_one_hashed_pip_call(host, old):
    """Отметки нет, она другая, она другого каталога (выпуск до перечня скопировал окружение вместе с ней
    и доставил пакеты поверх) или у рабочего окружения другой X.Y — окружение с нуля (копия унесла бы
    пакеты вне перечня), pip — один вызов строго по перечню, сам pip не обновляется."""
    mark = {"other-mark": f"{'0' * 64} {host.old.resolve()}", "other-python": f"{host.sha} {host.old.resolve()}",
            "copied-mark": f"{host.sha} {host.inst.resolve() / '.venvs' / 'B'}"}.get(old)
    if mark:
        (host.old / ".lock-sha256").write_text(mark + "\n", encoding="utf-8")
    if old == "other-python":
        (host.old / "bin" / "ver").write_text("(3, 11)", encoding="utf-8")
    r = host.run()
    assert r.returncode == 0, r.stdout + r.stderr
    new = (host.inst / "venv").resolve()
    assert new != host.old.resolve()
    assert host.calls() == [f"venv {new}", f"pip {new} " + PIP.format(lock=host.lock)]
    assert not (new / "kept").exists(), "окружение — копия рабочего, а не чистое"
    assert (new / ".lock-sha256").read_text(encoding="utf-8").strip() == f"{host.sha} {new}"
    assert (host.old / "kept").exists(), "рабочее окружение тронуто"


def test_the_same_list_copies_the_working_environment_without_pip(host):
    """Тот же перечень и тот же X.Y — копия рабочего, pip не зовётся (обновление без смены библиотек не
    ходит на PyPI); копия, а не то же окружение: прежнее остаётся откату."""
    (host.old / ".lock-sha256").write_text(f"{host.sha} {host.old.resolve()}\n", encoding="utf-8")
    r = host.run()
    assert r.returncode == 0, r.stdout + r.stderr
    new = (host.inst / "venv").resolve()
    assert new != host.old.resolve() and host.calls() == []
    assert (new / "kept").read_text(encoding="utf-8") == "old"
    assert (new / ".lock-sha256").read_text(encoding="utf-8").strip() == f"{host.sha} {new}", "отметка — не своего каталога"
    assert (host.inst / ".venvs" / ".prev").read_text(encoding="utf-8").strip() == str(host.old.resolve())
    assert host.old.is_dir()


@pytest.mark.parametrize("out, words", [
    ("WARNING: Retrying (Retry(total=4)) after connection broken\nERROR: No matching distribution found for x==1\n"
     "ERROR: второй строки нет в отказе\n",
     "окружение Python не собралось: ERROR: No matching distribution found for x==1 — рабочее не тронуто"),
    ("ERROR: THESE PACKAGES DO NOT MATCH THE HASHES FROM THE REQUIREMENTS FILE. If you have updated the package "
     "versions, please update the hashes.\n    x==1 from https://files.example.org/x.whl:\n",
     "файл библиотеки не сошёлся с перечнем выпуска — окружение Python не собрано, рабочее не тронуто"),
    ("", "окружение Python не собралось: pip закончил с отказом — рабочее не тронуто"),
])
def test_a_failed_pip_leaves_the_working_environment_and_writes_no_mark(host, out, words):
    host.fail.write_text(out, encoding="utf-8")
    r = host.run()
    assert r.returncode != 0 and r.stdout.strip() == f"DIE {words}", r.stdout + r.stderr
    assert (host.inst / "venv").resolve() == host.old.resolve(), "ссылка venv сдвинута"
    assert host.envs() == [host.old], "полусобранное окружение осталось"
    assert not (host.old / ".lock-sha256").exists() and not (host.inst / ".venvs" / ".prev").exists()


def test_the_caller_names_the_code_and_the_path(host, tmp_path):
    """Перенос с 4.2: перечень — из каталога поставки 5.0.0, окружение — по пути, записанному заранее."""
    code = tmp_path / "code"; code.mkdir()
    (code / "requirements.lock").write_text(LOCK, encoding="utf-8")
    host.lock.unlink()
    at = host.inst / ".venvs" / "u42"
    r = host.run(f'venv_build_next "{code}" "{at}"; echo "NEXT=$VENV_NEXT"')
    assert r.returncode == 0 and f"NEXT={at}" in r.stdout, r.stdout + r.stderr
    assert host.calls() == [f"venv {at}", f"pip {at} " + PIP.format(lock=code / "requirements.lock")]
    assert (at / ".lock-sha256").read_text(encoding="utf-8").strip() == f"{host.sha} {at.resolve()}"
    assert (host.inst / "venv").resolve() == host.old.resolve()


def test_a_release_without_the_list_is_not_built(tmp_path):
    """Поставку без перечня не поставит ни один хост — сборка отказывает до раскладки архива."""
    out = tmp_path / "out"; out.mkdir()
    build = (Path(__file__).resolve().parents[3] / "build_release.sh").read_text(encoding="utf-8")
    prog = "\n".join(["set -euo pipefail", f'ROOT="{tmp_path}"; OUT="{out}"', sh_func(build, "build_bot"), "build_bot"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp_path)})
    assert r.returncode != 0 and "requirements.lock" in r.stderr, r.stderr
    assert list(out.iterdir()) == []
