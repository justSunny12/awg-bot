"""Запуск частей и выключенный юнит бота (install/lib/parts.sh): обновление, откат, сторож и восстановление поднимают
части одной функцией `parts_start` (ждущим запуском и из ExecStartPre — без ожидания).

Свойства: юнит бота выключен (адаптер Telegram выключен — служба хоста сняла его с автозагрузки) — бот не
запускается ни одним путём, агент запускается; проверка после запуска молчание такого бота сбоем не считает;
включённый — запускается после агента и проверяется, как прежде.

Цена ошибки: бот без токена, поднятый мимо службы хоста, крутится по кругу Restart= после каждого обновления;
проверка после обновления считает его упавшим и уводит в откат.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_value, parts_life

pytestmark = pytest.mark.unit

AGENT = core_value("AGENT_SERVICE")
BOT = core_value("SERVICE")


def _run(tmp_path: Path, call: str, *, bot_on: bool) -> tuple[int, list[str], str]:
    log = tmp_path / "log"
    env = tmp_path / "bot.env"
    env.touch()                                      # файл токена на месте: выключен только юнит
    prog = "\n".join([
        "set -euo pipefail",
        f'PARTS_PAUSE_FILE="{tmp_path}/parts-paused"', f'BOT_ENV="{env}"',
        parts_life(),
        'warn() { echo "WARN $*" >&2; }; ok() { echo "OK $*"; }',
        'parts_owners() { :; }',
        f'BOT_ON={int(bot_on)}',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; local u="${{@: -1}}"; case "$1" in'
        '  is-enabled) [[ "$u" != "$SERVICE" || "$BOT_ON" == 1 ]] ;;'
        '  is-active) [[ "$u" != "$SERVICE" || "$BOT_ON" == 1 ]] ;;'
        '  *) return 0 ;; esac; }',
        f'rc=0; {call} || rc=$?; echo "rc=$rc"',
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return int(r.stdout.splitlines()[-1].removeprefix("rc=")), calls, r.stderr


@pytest.mark.parametrize("call", ["parts_start", "parts_start --quiet", "parts_start --no-block"])
@pytest.mark.parametrize("on", [False, True], ids=["disabled", "enabled"])
def test_the_bot_is_started_only_when_its_unit_is_enabled(tmp_path, call, on):
    rc, calls, _err = _run(tmp_path, call, bot_on=on)
    nb = "--no-block " if "no-block" in call else ""
    assert rc == 0
    assert f"systemctl start {nb}{AGENT}" in calls, calls
    assert (f"systemctl start {nb}{BOT}" in calls) is on, calls
    if on:
        assert calls.index(f"systemctl start {nb}{AGENT}") < calls.index(f"systemctl start {nb}{BOT}")


@pytest.mark.parametrize("on", [False, True], ids=["disabled", "enabled"])
def test_the_check_after_the_start_does_not_count_a_disabled_bot_as_failed(tmp_path, on):
    rc, _calls, err = _run(tmp_path, 'parts_start --quiet; parts_check "запущен"', bot_on=on)
    assert rc == 0 and BOT not in err, err


def test_the_check_still_counts_an_enabled_bot_that_did_not_come_up(tmp_path):
    rc, _calls, err = _run(tmp_path, 'BOT_ON=0; systemctl() { case "$1" in is-active) [[ "${@: -1}" != "$SERVICE" ]] ;; '
                                     '*) return 0 ;; esac; }; parts_check "запущен"', bot_on=True)
    assert rc == 2 and BOT in err, err
