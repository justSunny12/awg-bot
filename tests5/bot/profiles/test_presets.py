"""Пресеты предела трафика устройства (`keyboards/presets.py`): числа не выше предела профиля и сам он, затем «без своего
предела», «другое» и «Отмена».

Цена ошибки: кнопка «без лимита» шлёт число, «другое» не открывает ввод, пресет выше предела профиля — отказ на ровном месте.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import CancelCB, PresetCB
from awgbot.bot.inputs import GB
from awgbot.bot.keyboards.presets import DEVICE_PRESETS, device_limit_rows, device_presets
from awgbot.render import chat
from tests5.bot.profiles._card import labels


@pytest.mark.parametrize(("profile", "want"), [
    (0, (*DEVICE_PRESETS, 0)), (100 * GB, (10, 50, 100, 0)), (60 * GB, (10, 50, 60, 0)), (500 * GB, (10, 50, 100, 500, 0)),
    (5 * GB, (5, 0)), (GB // 2, (1, 0))])
def test_device_presets_stay_within_the_limit_of_the_profile_and_name_it(profile, want):
    assert device_presets(profile) == want


@pytest.mark.parametrize(("profile", "none"), [(0, chat.PRESET_NO_LIMIT), (60 * GB, chat.PRESET_AS_PROFILE)])
def test_a_device_without_its_own_limit_lives_in_the_one_of_the_profile(profile, none):
    back = CancelCB(kind="dev", ref=7)
    got = labels(device_limit_rows(7, profile, back))
    want = [(PresetCB(kind="devlimit", ref=7, val=v).pack(), chat.preset(v, gb=True)) for v in device_presets(profile) if v]
    assert got == [*want, (PresetCB(kind="devlimit", ref=7, val=0).pack(), none),
                   (PresetCB(kind="devlimit", ref=7, val=-1).pack(), chat.PRESET_OTHER), (back.pack(), chat.NO)]
