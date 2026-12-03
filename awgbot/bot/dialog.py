"""dialog.py — «диалог жив?»: кнопка экрана-диалога действует, только пока открыт тот диалог, что её показал.

Экран с тумблером или шагами помнит своё в данных диалога (FSM). Нажатие кнопки диалога, которого уже нет (закрыт
действием, перезапуском бота, открытием другого диалога) или который открыт для другого объекта, прочло бы пустые
или чужие данные — умолчание вместо того, что видел человек, — и повторило бы действие. Поэтому экран при открытии
ставит свою метку (вид и номер объекта), а обработчик кнопки берёт данные диалога только через неё: метки нет —
нажатие уходит дальше по маршрутам и падает в обработчик устаревшей кнопки (`handlers/stale.py`), ответ тот же, что
у любой устаревшей кнопки. Метка одна на чат: открыть один диалог — значит погасить кнопки прежнего.

Двойной тап: обновления диспетчер разбирает параллельно, второе нажатие приходит, пока первое ждёт агента. Кнопка с
действием берёт диалог `acting` (или `claim`/`take`): проверка и снятие метки — одним шагом под замком чата и до
вызова агента, так что второе нажатие видит диалог уже закрытым. Отказ агента возвращает метку — повтор нажатия
проходит, как прежде; удача оставляет диалог закрытым (данные, кроме метки, обработчик убирает сам, как раньше).

Проверка стоит перед первым чтением данных диалога, а не в начале обработчика: чтения объекта идут раньше, и «объекта
нет» говорится, как прежде, а не «кнопка устарела».
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Final

from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey

KEY: Final = "dialog"

# замок проверки-и-снятия на чат: хранилище диалогов может уступать цикл между чтением и записью; замков столько,
# сколько чатов администраторов, — не чистятся, чтобы ожидающий не остался со своим замком, а пришедший — с новым
_locks: dict[StorageKey, asyncio.Lock] = {}


def _tag(kind: str, ref: int) -> str:
    return f"{kind}:{int(ref)}"


async def opened(state: FSMContext, kind: str, ref: int = 0) -> None:
    """Диалог вида `kind` над объектом `ref` открыт: его кнопки живы до закрытия или открытия другого."""
    await state.update_data({KEY: _tag(kind, ref)})


async def reopen(state: FSMContext, kind: str, ref: int = 0) -> None:
    """Действие не удалось — диалог снова жив: повтор нажатия идёт с теми же данными."""
    await opened(state, kind, ref)


async def alive(state: FSMContext, kind: str, ref: int = 0) -> dict[str, Any]:
    """Данные живого диалога `kind`/`ref`; закрыт или чужой — нажатие уходит обработчику устаревшей кнопки."""
    data = await state.get_data()
    if data.get(KEY) != _tag(kind, ref):
        raise SkipHandler()
    return data


async def take(state: FSMContext, kind: str, ref: int = 0) -> dict[str, Any] | None:
    """Данные живого диалога с закрытием его одним шагом (до действия); закрыт или чужой — `None` (свой ответ
    вызывающего)."""
    lock = _locks.setdefault(state.key, asyncio.Lock())
    async with lock:
        data = await state.get_data()
        if data.get(KEY) != _tag(kind, ref):
            return None
        await state.update_data({KEY: None})
        return data


async def claim(state: FSMContext, kind: str, ref: int = 0) -> dict[str, Any]:
    """`take`, а закрыт или чужой — нажатие уходит обработчику устаревшей кнопки."""
    data = await take(state, kind, ref)
    if data is None:
        raise SkipHandler()
    return data


@asynccontextmanager
async def acting(state: FSMContext, kind: str, ref: int = 0) -> AsyncIterator[dict[str, Any]]:
    """Действие из диалога: `claim` до вызова агента, любой срыв внутри — `reopen` (отказ оставляет диалог живым)."""
    data = await claim(state, kind, ref)
    try:
        yield data
    except BaseException:
        await reopen(state, kind, ref)
        raise


__all__ = ["KEY", "acting", "alive", "claim", "opened", "reopen", "take"]
