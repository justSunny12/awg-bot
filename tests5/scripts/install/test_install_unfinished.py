"""Установщик поверх окружения кода без файла окружения службы хоста: установка прежней линии (4.2.x)
узнаётся по версии стоящего кода (ниже 5.0.0 или не прочитать), а первая установка 5.x, оборванная до
записи роли, идёт веткой остатка, и повтор команды установки её доводит.

Цена ошибки: человек исправил причину обрыва (чужой пользователь части, отказ useradd), повторил команду —
и получил ложное «здесь прежняя линия, только переносом», без пути вперёд, кроме сноса руками.
"""
from __future__ import annotations

import shutil

import pytest

from tests5.scripts.install import test_install_existing as existing

pytestmark = pytest.mark.unit


def _through_remainder() -> str:
    """Раздел прошлой установки вместе с веткой остатка — до создания каталогов новой установки."""
    src = existing.INSTALLER.read_text(encoding="utf-8")
    start, end = "# ── прошлая установка", 'log "создаю каталоги'
    assert start in src and end in src, "не нашли раздел прошлой установки и остатка — тест устарел"
    return "ASSUME_YES=0\n" + src[src.index(start):src.index(end)]


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(existing, "_existing_install_fragment", _through_remainder)
    return existing._Host(tmp_path)


def _unfinished(host, version: str) -> None:
    """Окружение кода собрано, роль не записана: core.env нет, раскладка настроек — новая."""
    host.installed(version, "server")
    shutil.rmtree(host.etc / "core")


def test_an_unfinished_first_install_of_the_new_line_is_finished_by_the_same_command(host):
    _unfinished(host, "5.0.0")
    r = host.run(["y"], tgz=host.archive("5.0.0"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ОШИБКА" not in r.stderr and "Что делаем?" not in r.stderr, r.stderr
    assert "CONTINUE_FRESH_INSTALL" in r.stdout, r.stdout
    assert not host.install.exists(), "остаток кода не убран — установка не пойдёт с нуля"
    assert host.etc.is_dir() and host.data.is_dir(), "ветка остатка тронула настройки или данные"
    assert host.updates() == [], host.calls()


@pytest.mark.parametrize("version", ["4.2.0", "4.2.0.3", None], ids=["old-code", "old-hotfix", "unknown-version"])
def test_the_previous_line_is_known_by_its_code_and_an_unknown_version_is_not_taken_for_the_new_one(host, version):
    _unfinished(host, version or "5.0.0")
    if version is None:
        (host.install / "awgbot" / "__version__.py").unlink()
    src = host.tmp / "src"
    (src / "install/lib").mkdir(parents=True)
    (src / "install/lib/upgrade42-switch.sh").write_text("")
    (src / "awg-bot.sh").write_text('echo "MOVE $2"; exit 1\n')
    before = host.snapshot()
    r = host.run(["y"], tgz=host.archive("5.0.0"), src_root=src)
    assert r.returncode == 1 and r.stderr.startswith("[install:ОШИБКА]") is (version is None), r.stdout + r.stderr
    assert host.snapshot() == before and host.changes() == [], host.calls()
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout
    # версия не прочитана — отказ своими словами, а не номером из пустоты; прочитана — дальше решает перенос
    assert "awg-bot v " not in r.stderr and ("MOVE go" in r.stdout) is (version is not None), r.stdout + r.stderr
