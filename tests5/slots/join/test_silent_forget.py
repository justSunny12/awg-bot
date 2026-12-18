"""Смена устройства слота кодом снимает тревогу «шлюз молчит» вместе с её отметкой (`_slot.device_gone`).

Цена ошибки: администратор заменил молчащий шлюз быстрее такта суждения — отметка «сказано» ушла с прочими ключами
прежнего устройства, а нить тревоги висит без отбоя: отбой говорится только после отметки.
"""
from __future__ import annotations

import json

from awgbot.agent.kernel.state import State
from awgbot.agent.slots import _slot
from awgbot.agent.slots.channel import silent

from ._make import accepted


def _state(w):
    return State(w.kernel, "st_slots", owner="slots", strict=True)


def test_a_replace_by_code_takes_the_alarm_off_with_its_mark(w):
    w.slot(1)
    with w.kernel.tx(immediate=True, owner="slots"):
        _state(w).put(f"{silent.KEY}_1", json.dumps({"why": "link", "at": "2026-12-18T00:00:00Z"}))
    accepted(w, kind="replace", slot=1)
    assert not _state(w).get(f"{silent.KEY}_1"), "отметка прежнего устройства осталась"
    assert _slot.silent_thread(1) in [t for t, _ in w.events("slots").withdrawn], "нить тревоги осталась без отбоя"
