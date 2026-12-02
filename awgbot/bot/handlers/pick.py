"""pick.py — выбор с отложенным применением: отметки экрана живут в данных диалога, тумблеры меняют только их,
применяет одна кнопка «✅ Применить».

Так устроены экраны выбора по списку (кому доступен раздел, доступ через шлюзы по устройствам): тумблер на экране
ничего не включает и никому не пишет, пока человек не нажал «Применить»; «⬅️ Назад» уводит без сохранения.

Отметки хранятся под одним ключом вместе с областью (`scope` — «rf:<профиль>», «rt_users»): отметки чужого экрана
не считаются — кнопка из старого сообщения другого профиля стартует с сохранённого, а «Применить» без отметок своей
области — устаревшая кнопка. Ключи — строками: хранилище диалогов может быть JSON.
"""
from __future__ import annotations

from typing import Any, Final, Mapping

from aiogram.fsm.context import FSMContext

KEY: Final = "pick"


async def load(state: FSMContext | None, scope: str, saved: Mapping[int, bool]) -> dict[int, bool]:
    """Отметки экрана `scope`: из диалога, если они для него, иначе сохранённые. Объекты, появившиеся после
    отметок, — по сохранённому; исчезнувшие — не считаются."""
    marks = await pending(state, scope)
    if marks is None:
        return dict(saved)
    return {k: marks.get(k, v) for k, v in saved.items()}


async def pending(state: FSMContext | None, scope: str) -> dict[int, bool] | None:
    """Отметки своей области из диалога или `None` — их нет или они чужие."""
    if state is None:
        return None
    pick: Any = (await state.get_data()).get(KEY) or {}
    if pick.get("scope") != scope:
        return None
    return {int(k): bool(v) for k, v in (pick.get("marks") or {}).items()}


async def store(state: FSMContext | None, scope: str, marks: Mapping[int, bool]) -> None:
    if state is None:                 # вызов без диалога (служебные пути): отметки не держим
        return
    await state.update_data(**{KEY: {"scope": scope, "marks": {str(k): bool(v) for k, v in marks.items()}}})


async def clear_keep(state: FSMContext | None) -> None:
    """Сбросить диалог, но оставить отметки: переход во вложенный экран и возврат из него не должны молча терять
    выбор, который ещё не применён."""
    if state is None:
        return
    kept = (await state.get_data()).get(KEY)
    await state.clear()
    if kept:
        await state.update_data(**{KEY: kept})


async def drop(state: FSMContext | None) -> None:
    """Отметки отслужили (применены или экран ушёл)."""
    if state is not None:
        await state.update_data(**{KEY: None})


def changed(marks: Mapping[int, bool], saved: Mapping[int, bool]) -> dict[int, bool]:
    """Что применить: {id: новое состояние} только там, где отметка отличается."""
    return {k: v for k, v in marks.items() if k in saved and bool(saved[k]) != bool(v)}


def toggle_all(marks: Mapping[int, bool]) -> dict[int, bool]:
    """«Все …»: ✅ (все отмечены) — снять все, ☑️ — отметить все."""
    on = not (marks and all(marks.values()))
    return {k: on for k in marks}


__all__ = ["KEY", "changed", "clear_keep", "drop", "load", "pending", "store", "toggle_all"]
