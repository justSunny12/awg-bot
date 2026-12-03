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

Взятый диалог помечен отметкой «взято» (вид, объект, счётчик), а не пустым местом: пока действие ждёт агента,
человек может открыть другой диалог или закрыть этот. Метка возвращается, только если в данных всё ещё своя
отметка, — иначе отказ агента погасил бы кнопки нового экрана и оживил кнопки старого с данными по умолчанию.

Проверка стоит перед первым чтением данных диалога, а не в начале обработчика: чтения объекта идут раньше, и «объекта
нет» говорится, как прежде, а не «кнопка устарела».

Кнопка с секретом вне диалога (выдача конфига с главной, из выбора, из карточки) метки не имеет: её экран не открывает
диалога, и открытие гасило бы кнопки соседнего. Её берёт нажатое сообщение (`pressing`): номер сообщения ложится в
данные диалога под замком чата до вызова агента, второе нажатие того же сообщения — во время выдачи и после неё —
уходит обработчику устаревшей кнопки, а срыв внутри номер снимает, и повтор выдаёт, как прежде. Номер живёт в данных
диалога, а не рядом в памяти: данные у каждого диспетчера свои, а последних `PRESSED_MAX` хватает — взятое сообщение
выдача удаляет (не удалилось — гасит), и отметка нужна только нажатиям, уже стоящим в очереди обновлений.
"""
from __future__ import annotations

import asyncio
import itertools
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, Final

from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey

KEY: Final = "dialog"
PRESSED: Final = "pressed"
PRESSED_MAX: Final = 16

# замок проверки-и-снятия на чат: хранилище диалогов может уступать цикл между чтением и записью; замков столько,
# сколько чатов администраторов, — не чистятся, чтобы ожидающий не остался со своим замком, а пришедший — с новым
_locks: dict[StorageKey, asyncio.Lock] = {}
# счётчик отметок «взято»: одинаковый вид и объект у двух взятий подряд не дают одинаковой отметки
_taken = itertools.count(1)


def _tag(kind: str, ref: int) -> str:
    return f"{kind}:{int(ref)}"


def _lock(state: FSMContext) -> asyncio.Lock:
    return _locks.setdefault(state.key, asyncio.Lock())


async def opened(state: FSMContext, kind: str, ref: int = 0) -> None:
    """Диалог вида `kind` над объектом `ref` открыт: его кнопки живы до закрытия или открытия другого."""
    await state.update_data({KEY: _tag(kind, ref)})


async def alive(state: FSMContext, kind: str, ref: int = 0) -> dict[str, Any]:
    """Данные живого диалога `kind`/`ref`; закрыт или чужой — нажатие уходит обработчику устаревшей кнопки."""
    data = await state.get_data()
    if data.get(KEY) != _tag(kind, ref):
        raise SkipHandler()
    return data


async def take(state: FSMContext, kind: str, ref: int = 0) -> dict[str, Any] | None:
    """Данные живого диалога с закрытием его одним шагом (до действия); закрыт или чужой — `None` (свой ответ
    вызывающего). В возвращённых данных под `KEY` — отметка взятия: её ждут `reopen` и `settle`."""
    async with _lock(state):
        data = await state.get_data()
        if data.get(KEY) != _tag(kind, ref):
            return None
        mark = f"taken:{_tag(kind, ref)}:{next(_taken)}"
        await state.update_data({KEY: mark})
        return {**data, KEY: mark}


async def reopen(state: FSMContext, taken: Mapping[str, Any], kind: str, ref: int = 0) -> bool:
    """Действие не удалось — диалог снова жив: повтор нажатия идёт с теми же данными. `taken` — данные от `take`;
    за время действия открыт другой диалог или этот закрыт — метку не возвращаем (`False`)."""
    async with _lock(state):
        if (await state.get_data()).get(KEY) != taken.get(KEY):
            return False
        await opened(state, kind, ref)
        return True


async def settle(state: FSMContext, taken: Mapping[str, Any], data: Mapping[str, Any]) -> bool:
    """Действие удалось частью: шаг снят, данные диалога — `data`, отметка взятия остаётся — `reopen` по ней ещё
    вернёт метку. Открыт другой диалог или этот закрыт — данные не трогаем (`False`)."""
    async with _lock(state):
        if (await state.get_data()).get(KEY) != taken.get(KEY):
            return False
        await state.set_state(None)
        await state.set_data({**data, KEY: taken.get(KEY)})
        return True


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
        await reopen(state, data, kind, ref)
        raise


async def _held(state: FSMContext) -> list[int]:
    return [int(i) for i in (await state.get_data()).get(PRESSED) or []]


@asynccontextmanager
async def pressing(state: FSMContext, mid: int) -> AsyncIterator[None]:
    """Действие с секретом по кнопке сообщения `mid` вне диалога: сообщение взято одним шагом до вызова агента;
    взято уже — нажатие уходит обработчику устаревшей кнопки; любой срыв внутри снимает взятие — повтор проходит."""
    mid = int(mid)
    async with _lock(state):
        held = await _held(state)
        if mid in held:
            raise SkipHandler()
        await state.update_data({PRESSED: (held + [mid])[-PRESSED_MAX:]})
    try:
        yield
    except BaseException:
        async with _lock(state):
            held = await _held(state)
            if mid in held:
                await state.update_data({PRESSED: [i for i in held if i != mid]})
        raise


__all__ = ["KEY", "PRESSED", "PRESSED_MAX", "acting", "alive", "claim", "opened", "pressing", "reopen", "settle",
           "take"]
