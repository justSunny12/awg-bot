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
нет» говорится, как прежде, а не «кнопка устарела». Где что читать, помнит сам диалог (слой продления) или действие
чтений не ждёт, — проверка первой: «объекта нет» скажет чтение или отказ действия, а у закрытого слоя кнопка устарела.

Кнопка с секретом вне диалога (выдача конфига с главной, из выбора, из карточки) метки не имеет: её экран не открывает
диалога, и открытие гасило бы кнопки соседнего. Её берёт нажатое сообщение (`pressing`) — первым шагом обработчика,
до чтений агента: второе нажатие того же сообщения, пока первое читает, выдаёт и после выдачи, получает `Taken`.
Взятие снимается, если дело кончилось без выдачи (выбор, всплывашка, отказ агента), и остаётся, как только нажатое
пошло под удаление (`Press.seal`): Telegram мог его уже убрать, и повтор прислал бы ключ второй раз. Отметки живут
в памяти рядом с замками, а не в данных диалога: данные стирают «⬅️ В меню», `/start` и `settle`, а нажатие, уже
стоящее в очереди обновлений, их переживает. Память — своя у каждого хранилища диалогов (у каждого диспетчера);
последних `PRESSED_MAX` на чат хватает — взятое сообщение выдача удаляет, и отметка нужна только очереди. Перезапуск
отметки стирает: нажатие на уже удалённое сообщение ловит выдача по ответу Telegram «не найдено».
"""
from __future__ import annotations

import asyncio
import itertools
import weakref
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, Final

from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import BaseStorage, StorageKey

KEY: Final = "dialog"
# вид экрана, который сам — черновик в данных диалога: «Отмена» ввода поверх него снимает только шаг, введённое цело
DRAFT: Final = "draft_of"
PRESSED_MAX: Final = 16

# замок проверки-и-снятия на чат: хранилище диалогов может уступать цикл между чтением и записью; замков столько,
# сколько чатов администраторов, — не чистятся, чтобы ожидающий не остался со своим замком, а пришедший — с новым
_locks: dict[StorageKey, asyncio.Lock] = {}
# счётчик отметок «взято»: одинаковый вид и объект у двух взятий подряд не дают одинаковой отметки
_taken = itertools.count(1)
# взятые нажатые сообщения: хранилище диалогов → чат → номера; проверка и отметка идут без ожидания между ними, и
# замок им не нужен
_pressed: weakref.WeakKeyDictionary[BaseStorage, dict[StorageKey, list[int]]] = weakref.WeakKeyDictionary()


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


class Taken(Exception):
    """Нажатое сообщение уже взято другим нажатием: ответ — всплывашка устаревшей кнопки, меню не трогается."""


class Press:
    """Взятие нажатого сообщения; `seal` — нажатое пошло под удаление, взятие остаётся и при срыве."""

    __slots__ = ("sealed",)

    def __init__(self) -> None:
        self.sealed = False

    def seal(self) -> None:
        self.sealed = True


@asynccontextmanager
async def pressing(state: FSMContext, mid: int) -> AsyncIterator[Press]:
    """Действие с секретом по кнопке сообщения `mid` вне диалога: сообщение взято до вызова агента; взято уже —
    `Taken`. Выход без `seal` (выбор, всплывашка, срыв) взятие снимает — повтор проходит."""
    mid = int(mid)
    held = _pressed.setdefault(state.storage, {}).setdefault(state.key, [])
    if mid in held:
        raise Taken()
    held.append(mid)
    del held[:-PRESSED_MAX]
    press = Press()
    try:
        yield press
    finally:
        if not press.sealed and mid in held:
            held.remove(mid)


__all__ = ["DRAFT", "KEY", "PRESSED_MAX", "Press", "Taken", "acting", "alive", "claim", "opened", "pressing", "reopen",
           "settle", "take"]
