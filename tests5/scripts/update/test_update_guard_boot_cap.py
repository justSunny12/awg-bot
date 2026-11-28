"""awg-bot.sh: сторож обновления после перезагрузки не длиннее своего окна.

Таймер сторожа уносит перезагрузка; на старте службы (`__update_guard --start`)
он взводится заново на остаток окна по стенным часам. Часы после загрузки бывают
позади момента взвода (шлюз без RTC, старая отметка fake-hwclock): остаток
выходит длиннее окна, а таймер монотонный — поздняя подводка часов его уже не
сократит. Остаток ограничен окном сверху; часы впереди — как прежде (не меньше
guard_boot_minutes).

Цена ошибки: молчащая новая версия держит шлюз без связи час вместо десяти
минут, без fake-hwclock — дни: сторожа фактически нет. Скрипт настоящий
(обвязка — tests/unit/test_update_guard.py), часы — правкой отметки AT.
"""
from __future__ import annotations

import time

import pytest

from tests5.scripts.update.test_update_guard import _guard_state, _Host

pytestmark = pytest.mark.unit


def _boot(tmp_path, shift_s: int) -> int:
    """Перезагрузка: отметка взвода сдвинута на `shift_s` секунд от «сейчас»; минуты нового таймера."""
    host = _Host(tmp_path)
    host.post_update()
    st = _guard_state(host)
    st["AT"] = str(int(time.time()) + shift_s)
    (host.rootdir / "update-guard").write_text("".join(f"{k}={v}\n" for k, v in st.items()), encoding="utf-8")
    host.guard("--start")
    run = [c for c in host.log() if c.startswith("systemd-run")]
    assert len(run) == 1, host.log()
    return int(run[0].split("--on-active=", 1)[1].split("min", 1)[0])


@pytest.mark.parametrize("ahead_s", [3600, 60, 30 * 86400], ids=["an-hour", "a-minute", "a-month"])
def test_a_clock_behind_the_arming_gives_no_more_than_the_window(tmp_path, ahead_s):
    assert _boot(tmp_path, ahead_s) == 10


@pytest.mark.parametrize("ago_s, minutes", [(180, 7), (11 * 60, 5), (0, 10)], ids=["3-min-ago", "past-the-window", "now"])
def test_a_clock_ahead_keeps_the_rest_and_the_floor_after_the_boot(tmp_path, ago_s, minutes):
    assert _boot(tmp_path, -ago_s) == minutes
