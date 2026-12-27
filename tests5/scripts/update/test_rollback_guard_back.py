"""awg-bot.sh: `rollback` неподтверждённого обновления и сторож (cmd_rollback, rollback_rescue —
install/lib/rollback.sh; update_guard_rearm — install/lib/updhold.sh; конец возврата — prevreturn.sh).

На время отката таймер сторожа остановлен, его состояние остаётся. Откат состоялся — состояние снимает
исполнитель возврата; не состоялся (отказ в окне останова, прежний код неполон, прежний код не встал) —
таймер, если он стоял, снова взведён на остаток окна: не меньше минуты и не больше окна.

Цена ошибки: обновление, откат которого не состоялся, остаётся без сторожа — новая версия, не вышедшая на
связь, работает дальше без решения; или сторож переживает состоявшийся откат и решает над прежней версией.
Скрипт настоящий целиком; таймер и systemd-run — подставные.
"""
from __future__ import annotations

import re

import pytest

from awgbot.render.updates import LOST
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit


def _hook(host, text: str) -> None:
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def _guarded(tmp_path) -> tuple[_Cross, int]:
    """Обновление через линию под сторожем, снимок не запечатан (прежний код — в .prev-code); ответ — хост и
    окно сторожа в минутах, с которым его взвела вторая половина."""
    host = _Cross(tmp_path)
    host.post_update()
    armed = [ln for ln in host.log() if ln.startswith("systemd-run") and "__update_guard" in ln]
    assert armed, host.log()
    window = int(re.search(r"--on-active=(\d+)min", armed[-1]).group(1))
    host.live()
    host.calls.write_text("", encoding="utf-8")
    return host, window


def _state(host) -> bool:
    return (host.rootdir / "update-guard").exists()


def _rearmed(host) -> list[int]:
    return [int(m.group(1)) for ln in host.log() if ln.startswith("systemd-run") and "__update_guard" in ln
            for m in [re.search(r"--on-active=(\d+)min", ln)] if m]


def test_a_rollback_that_took_place_takes_the_guard_state_away_and_does_not_rearm(tmp_path):
    host, _ = _guarded(tmp_path)
    r = host.run("rollback", typed="rollback", timer_rc=0)
    assert r.returncode == 0, r.stdout + r.stderr
    assert LOST[1:] not in r.stdout + r.stderr, "потеря сделанного после — смысл ручного возврата, о ней сказано до него"
    assert host.whose() == "old"
    assert not _state(host) and not (host.data / "update-guard").exists()
    assert _rearmed(host) == [], host.log()


def _fail_stop(host) -> None:
    _hook(host, "parts_down() { return 3; }")


def _fail_incomplete(host) -> None:
    (host.inst / ".prev-code" / "awgbot" / "__main__.py").unlink()


def _fail_not_up(host) -> None:
    _hook(host, "restore_prev_code() { return 1; }")


@pytest.mark.parametrize("fail", [_fail_stop, _fail_incomplete, _fail_not_up], ids=["stop", "incomplete", "not-up"])
def test_a_rollback_that_did_not_take_place_rearms_a_standing_timer_for_the_rest(tmp_path, fail):
    host, window = _guarded(tmp_path)
    fail(host)
    r = host.run("rollback", typed="rollback", timer_rc=0)
    assert r.returncode != 0, r.stdout + r.stderr
    assert host.whose() == "new" and _state(host)
    again = _rearmed(host)
    assert len(again) == 1 and 1 <= again[0] <= window, host.log()


@pytest.mark.parametrize("fail", [_fail_stop, _fail_incomplete, _fail_not_up], ids=["stop", "incomplete", "not-up"])
def test_a_timer_that_was_not_standing_is_not_armed_by_a_failed_rollback(tmp_path, fail):
    host, _ = _guarded(tmp_path)
    fail(host)
    r = host.run("rollback", typed="rollback", timer_rc=3)
    assert r.returncode != 0, r.stdout + r.stderr
    assert _state(host) and _rearmed(host) == [], host.log()


def test_without_a_guard_a_failed_rollback_arms_nothing(tmp_path):
    host = _Cross(tmp_path).sealed()
    _fail_stop(host)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback", timer_rc=0)
    assert r.returncode == 3, r.stdout + r.stderr
    assert not _state(host) and _rearmed(host) == [], host.log()
