"""«Удалить и поставить заново» внешнего установщика — тот же вход, что у `uninstall`.

После подтверждений установщик спрашивает установленный `awg-bot __install_gate`: 75 — хост занят (идёт
обновление или откат, новая версия под сторожем, служба хоста выполняет задание), причина уже на экране — выход
без сноса. Иной код или скрипта нет (установка сломана, версия без команды) — снос идёт, как шёл.

Цена ошибки: снос посреди обновления — два установщика разом; посреди задания службы хоста — снос молча ждал
его конца или рвал его на середине.
"""
from __future__ import annotations

import pytest

from tests5.scripts.install.test_install_existing import _Host

pytestmark = pytest.mark.unit

ANSWERS = {"server": ["2", "y", "УДАЛИТЬ"], "gateway": ["2", "y"]}


@pytest.fixture
def host(tmp_path):
    return _Host(tmp_path)


def _bot(host: _Host, rc: int) -> None:
    bot = host.install / "awg-bot.sh"
    bot.write_text('#!/bin/sh\necho "awg-bot $*" >> "$CALLS"\n'
                   f'if [ "$1" = __install_gate ]; then echo "DUMMY reason" >&2; exit {rc}; fi\nexit 0\n',
                   encoding="utf-8")
    bot.chmod(0o755)


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_a_busy_host_is_not_wiped(host, role):
    host.installed("5.0.0", role)
    _bot(host, 75)
    before = host.snapshot()
    r = host.run(ANSWERS[role], tgz=host.archive("5.0.1"))
    assert r.returncode == 1, r.stdout + r.stderr
    assert host.changes() == ["awg-bot __install_gate"], host.calls()
    assert host.snapshot() == before, "занятый хост снесён"
    assert "DUMMY reason" in r.stderr and "CONTINUE_FRESH_INSTALL" not in r.stdout


def test_the_gate_is_asked_only_after_the_questions(host):
    host.installed("5.0.0", "server")
    _bot(host, 75)
    r = host.run(["2", "y", "нет"], tgz=host.archive("5.0.1"))
    assert r.returncode == 0 and host.changes() == [], host.calls()


@pytest.mark.parametrize("how", ["other_code", "no_script"])
def test_the_wipe_goes_on_when_the_gate_cannot_answer(host, how):
    host.installed("5.0.0", "server")
    if how == "other_code":
        _bot(host, 1)
    else:
        (host.install / "awg-bot.sh").unlink()
    r = host.run(ANSWERS["server"], tgz=host.archive("5.0.1"))
    assert r.returncode == 0 and "CONTINUE_FRESH_INSTALL" in r.stdout, r.stdout + r.stderr
    calls = host.changes()
    assert "systemctl disable --now awg-bot" in calls and not host.install.exists(), calls
    assert "DUMMY reason" not in r.stderr, "слова установки, у которой команды нет, — на экран"
    if how == "other_code":
        assert calls.index("awg-bot __install_gate") < calls.index("systemctl disable --now awg-bot"), calls
