"""Отложенный выбор (`bot/handlers/pick.py`): отметки своей области в данных диалога, чужие не считаются, сброс
диалога их бережёт, применяется только отличие.

Цена ошибки: тумблер чужого экрана применяется к другому профилю, «✖️ Отмена» вложенного экрана теряет
неприменённый выбор, «Применить» шлёт агенту то, что не менялось.
"""
from __future__ import annotations

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.bot.handlers import pick


def _state() -> FSMContext:
    return FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=7, user_id=7))


async def test_marks_of_the_own_scope_override_the_saved_ones_and_new_objects_follow_the_saved():
    state = _state()
    await pick.store(state, "rf:3", {1: False, 2: True, 9: True})
    assert await pick.load(state, "rf:3", {1: True, 2: True, 5: False}) == {1: False, 2: True, 5: False}
    assert await pick.pending(state, "rf:3") == {1: False, 2: True, 9: True}


async def test_marks_of_another_scope_do_not_count():
    state = _state()
    await pick.store(state, "rf:3", {1: False})
    assert await pick.pending(state, "rf:4") is None
    assert await pick.load(state, "rf:4", {1: True}) == {1: True}
    assert await pick.pending(None, "rf:3") is None and await pick.load(None, "rf:3", {1: True}) == {1: True}


async def test_clear_keep_drops_the_dialog_but_keeps_the_marks():
    state = _state()
    await state.set_state("Edit:value")
    await state.update_data(other=1)
    await pick.store(state, "rt_users", {4: True})
    await pick.clear_keep(state)
    assert await state.get_state() is None
    assert await state.get_data() == {pick.KEY: {"scope": "rt_users", "marks": {"4": True}}}
    await pick.drop(state)
    assert await pick.pending(state, "rt_users") is None
    empty = _state()
    await pick.clear_keep(empty)
    assert await empty.get_data() == {}


def test_changed_is_only_the_difference_with_the_saved():
    assert pick.changed({1: True, 2: False, 3: True}, {1: True, 2: True}) == {2: False}


def test_toggle_all_clears_when_all_are_on_and_sets_otherwise():
    assert pick.toggle_all({1: True, 2: True}) == {1: False, 2: False}
    assert pick.toggle_all({1: True, 2: False}) == {1: True, 2: True}
    assert pick.toggle_all({}) == {}
