"""Пресеты чисел (`keyboards/presets.py`) и тумблер «уведомить»: раскладка 4.2.0 — числа по три, «без лимита» и
«другое» рядом, выход последним (под приглашением — отмена реестра), тумблер первым рядом своим колбэком.

Цена ошибки: кнопка «без лимита» шлёт число, «другое» не открывает ввод, отмена под приглашением уходит в
«кнопка устарела», тумблер переключает не тот экран.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import CancelCB, ClientCB, PresetCB
from awgbot.bot.inputs import GB
from awgbot.bot.keyboards.presets import (DEVICE_PRESETS, DEVS_PRESETS, TRAFFIC_PRESETS, device_limit_kb, device_presets,
                                          presets_kb)
from awgbot.render import chat


def _data(markup) -> list[list[str]]:
    return [[b.callback_data for b in row] for row in markup.inline_keyboard]


def test_devices_presets_with_the_toggle_and_the_cancel_of_the_prompt():
    kb = presets_kb("cli_devs", 3, DEVS_PRESETS, CancelCB(kind="edit", ref=3), notify=True)
    p = [PresetCB(kind="cli_devs", ref=3, val=v).pack() for v in (1, 2, 3, 5, 10, 0, -1)]
    assert _data(kb) == [[ClientCB(action="ntf_cli_devs", client_id=3).pack()], p[:3], p[3:5], p[5:],
                         [CancelCB(kind="edit", ref=3).pack()]]


def test_traffic_presets_without_the_toggle_go_back_by_the_given_callback():
    back = ClientCB(action="edit", client_id=4)
    kb = presets_kb("cli_traffic", 4, TRAFFIC_PRESETS, back)
    p = [PresetCB(kind="cli_traffic", ref=4, val=v).pack() for v in (50, 100, 200, 500, 0, -1)]
    assert _data(kb) == [p[:3], p[3:4], p[4:], [back.pack()]]
    on = presets_kb("cli_traffic", 4, TRAFFIC_PRESETS, back, notify=True).inline_keyboard[0][0].text
    off = presets_kb("cli_traffic", 4, TRAFFIC_PRESETS, back, notify=False).inline_keyboard[0][0].text
    assert on != off


def test_without_zero_there_is_no_unlimited_button():
    kb = presets_kb("new_devs", 0, (1, 2), "x:edit:0")
    assert _data(kb)[-2] == [PresetCB(kind="new_devs", ref=0, val=-1).pack()]


@pytest.mark.parametrize(("profile", "want"), [
    (0, (*DEVICE_PRESETS, 0)), (100 * GB, (10, 50, 100, 0)), (60 * GB, (10, 50, 60, 0)), (500 * GB, (10, 50, 100, 500, 0)),
    (5 * GB, (5, 0)), (GB // 2, (1, 0))])
def test_device_presets_stay_within_the_limit_of_the_profile_and_name_it(profile, want):
    assert device_presets(profile) == want


@pytest.mark.parametrize(("profile", "none"), [(0, chat.PRESET_NO_LIMIT), (60 * GB, chat.PRESET_AS_PROFILE)])
def test_a_device_without_its_own_limit_lives_in_the_one_of_the_profile(profile, none):
    back = ClientCB(action="edit", client_id=4)
    rows = device_limit_kb(7, profile, back).inline_keyboard
    assert [b.text for b in rows[0]] == [chat.preset(v, gb=True) for v in device_presets(profile)[:3]]
    assert [(b.text, b.callback_data) for b in rows[1]] == [
        (none, PresetCB(kind="devlimit", ref=7, val=0).pack()), (chat.PRESET_OTHER, PresetCB(kind="devlimit", ref=7, val=-1).pack())]
