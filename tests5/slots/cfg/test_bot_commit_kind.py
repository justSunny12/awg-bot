"""Вид коммитов бота шлюза: токен, введённый кнопкой, — данные (часть отпечатка копии).

Цена ошибки: токен без ответа мессенджера даёт коммит «счётчики» — такт копии не просыпается и
копия держит прежний отпечаток токена.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import DATA, Commit

from .._make import TOKEN


def _slots(w, act) -> list[str]:
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    with w.admin_acts():
        act()
    return [c.kind for c in got if "slots" in c.owners]


def test_a_token_without_the_messenger_answer_is_a_data_commit(w):
    w.usable_slot(1)
    assert _slots(w, lambda: w.slots.bot_put(1, TOKEN, None))[:1] == [DATA]


