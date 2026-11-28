"""awg-bot.sh: окружение прежней версии — только из каталога окружений установки.

Путь окружения, на которое откат набора переключает ссылку `venv`, приходит из
файла каталога данных (`update-hold`, `ENV=`), а `venv/bin/python` исполняют
юниты root. Путь не из `$INSTALL_DIR/.venvs` (абсолютный мимо него, с `..`,
ссылка наружу) — отказ отката набора до подмены кода; сама смена ссылки
(`venv_rollback`) такой путь тоже не берёт.

Цена ошибки: запись в каталог данных превращалась бы в исполнение чужого
интерпретатора от root при следующем откате набора. Скрипт настоящий (обвязка —
tests/unit/test_update_guard.py).
"""
from __future__ import annotations

import os

import pytest

from tests5.scripts.update.test_update_guard import _Host

pytestmark = pytest.mark.unit


def _held(tmp_path) -> _Host:
    host = _Host(tmp_path)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    return host


def _hold_env(host: _Host, env: str) -> None:
    path = host.rootdir / "update-hold"
    text = "".join(f"ENV={env}\n" if ln.startswith("ENV=") else ln + "\n"
                   for ln in path.read_text(encoding="utf-8").splitlines())
    path.write_text(text, encoding="utf-8")


def _outside(host: _Host) -> str:
    other = host.tmp / "elsewhere" / "env"
    (other / "bin").mkdir(parents=True)
    return str(other)


@pytest.mark.parametrize("how", ["absolute", "dotdot", "link"])
def test_an_env_outside_the_install_refuses_the_revert_before_the_code_is_swapped(tmp_path, how):
    host = _held(tmp_path)
    other = _outside(host)
    if how == "absolute":
        env = other
    elif how == "dotdot":
        env = f"{host.inst}/.venvs/../../elsewhere/env"
    else:
        env = f"{host.inst}/.venvs/DUMMY-link"
        os.symlink(other, env)
    _hold_env(host, env)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_revert")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "не из каталога окружений установки" in r.stderr and "откат набора не выполнен" in r.stderr
    assert host.whose() == "new" and host.venv() == host.env_new, "ссылка venv или код сменились"
    assert (host.inst / ".hold-code" / "whose").read_text(encoding="utf-8") == "old"
    assert host.log()[-2:] == ["systemctl start awg-agent", "systemctl start awg-bot"]


def test_the_switch_of_the_link_takes_no_path_from_outside(tmp_path):
    """Сторож (ссылка из .venvs/.prev): путь мимо каталога окружений — ссылка не тронута."""
    host = _Host(tmp_path)
    host.post_update()
    other = _outside(host)
    (host.inst / ".venvs" / ".prev").write_text(f"{other}\n", encoding="utf-8")
    r = host.guard()
    assert host.whose() == "old" and host.venv() == host.env_new, r.stdout + r.stderr
    assert "не из каталога окружений установки" in r.stderr


def test_the_env_of_the_install_still_comes_back(tmp_path):
    host = _held(tmp_path)
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old" and host.venv() == host.env_old
