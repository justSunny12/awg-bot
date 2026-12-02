"""Пресеты чисел (`keyboards/presets.py`) и тумблер «уведомить»: раскладка 4.2.0 — числа по три, «без лимита» и
«другое» рядом, выход последним (под приглашением — отмена реестра), тумблер первым рядом своим колбэком.

Цена ошибки: кнопка «без лимита» шлёт число, «другое» не открывает ввод, отмена под приглашением уходит в
«кнопка устарела», тумблер переключает не тот экран.
"""
from __future__ import annotations

from awgbot.bot.callbacks import CancelCB, ClientCB, PresetCB
from awgbot.bot.keyboards.presets import DEVS_PRESETS, TRAFFIC_PRESETS, presets_kb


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
