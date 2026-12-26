"""Уборка окружений Python (`venv_prune`), когда каталог установки лежит за символической ссылкой.

Функции — из настоящего awg-bot.sh; каталог установки — ссылка `opt -> real` (так бывает, когда /opt
перенесён на другой диск). Ссылка `venv` и записи удержания, сторожа и снимка хранят пути без ссылок —
как их пишут сами шаги обновления; обход `.venvs` идёт по пути со ссылкой."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat, sh_func

SRC = flat()


class _Host:
    def __init__(self, tmp: Path) -> None:
        self.real = tmp / "real"
        self.envs = self.real / ".venvs"
        for name in ("A", "B", "C", "D", "E"):
            (self.envs / name / "bin").mkdir(parents=True)
        self.inst = tmp / "opt"
        self.inst.symlink_to(self.real)
        # ссылка venv — на рабочее окружение, путь без ссылок
        (self.real / "venv").symlink_to(self.envs.resolve() / "A")
        self.state = tmp / "state"; self.state.mkdir()

    def run(self, body: str = "venv_prune") -> subprocess.CompletedProcess:
        prog = "\n".join([
            "set -euo pipefail",
            f'INSTALL_DIR="{self.inst}"; UPDATE_ROOT_DIR="{self.state}"',
            'UPDATE_HOLD_FILE="$UPDATE_ROOT_DIR/update-hold"; UPDATE_GUARD="$UPDATE_ROOT_DIR/update-guard"',
            'PREV_DATA="$INSTALL_DIR/.prev-data"',
            'log() { :; }; warn() { :; }',
            *(sh_func(SRC, n) for n in ("hold_get", "prev_data_get", "venv_prune")), body])
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                              env={"PATH": "/usr/bin:/bin"})

    def left(self) -> list[str]:
        return sorted(d.name for d in self.envs.iterdir() if d.is_dir())


@pytest.fixture
def host(tmp_path: Path) -> _Host:
    return _Host(tmp_path)


def test_the_working_environment_survives_an_install_dir_behind_a_link(host):
    """Каталог установки за ссылкой: рабочее окружение остаётся, прочие уходят. Сверяй уборка полные
    пути, она снесла бы и рабочее — после фиксации обновления все три части без интерпретатора, а первая
    установка кончается «служба хоста не запустилась» без причины."""
    r = host.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.left() == ["A"], "уборка за ссылкой оставила не рабочее окружение, а это"
    assert (host.inst / "venv" / "bin").is_dir(), "ссылка venv смотрит в пустоту"


def test_held_guarded_and_snapshot_environments_survive_behind_a_link(host):
    """Окружение шага набора (удержание), сторожа (.venvs/.prev) и зафиксированного снимка — их пути
    записаны без ссылок; уборка их не трогает: им вернутся откат сторожа, откат набора и `awg-bot rollback`.
    Лишнее (E) уходит."""
    real_envs = host.envs.resolve()
    (host.state / "update-hold").write_text(f"PREV=4.8.0\nENV={real_envs / 'B'}\nAT=1\nRUN=x\n", encoding="utf-8")
    (host.state / "update-guard").write_text("VERSION=4.9.0\nPREV=4.8.0\n", encoding="utf-8")
    (host.envs / ".prev").write_text(f"{real_envs / 'C'}\n", encoding="utf-8")
    (host.real / ".prev-data").mkdir()
    (host.real / ".prev-data" / "meta").write_text(f"PREV=4.7.0\nAT=1\nENV={real_envs / 'D'}\nDONE=2\n",
                                                    encoding="utf-8")
    r = host.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.left() == ["A", "B", "C", "D"], "за ссылкой ушло окружение, которое держит откат"
    assert (host.envs / ".prev").exists(), "при взведённом стороже запись его окружения снята"


def test_without_a_guard_the_prev_record_goes_and_a_repeat_changes_nothing(host):
    """Сторож не взведён — запись .venvs/.prev снимается; повторная уборка ничего больше не уносит."""
    (host.envs / ".prev").write_text(f"{host.envs.resolve() / 'C'}\n", encoding="utf-8")
    r = host.run("venv_prune; venv_prune")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.left() == ["A"] and not (host.envs / ".prev").exists()
