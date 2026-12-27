"""resolve.py — имена списка входа в адреса разом, поверх памяти ответов (`common/names.Remembered`).

Таблицу собирают и такт сверки, и экраны. Годный ответ памяти — сразу, в сеть идут только промахи, каждый в
своём потоке. Срок порта — на одно имя, и подряд N молчащих имён стоили бы N сроков: чтение списка и такт
сверки упирались бы в свой потолок уже на двух. Потоки — только под промахи: сборка таблицы при всех именах в
памяти (обычный случай такта) их не заводит.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Final, Sequence

from awgbot.common.names import Remembered

_WORKERS: Final = 32                     # потоков на разрешение имён одного списка


def _at_once(names: Sequence[str], resolve: Callable[[str], list[str]]) -> dict[str, list[str]]:
    """Адреса каждого имени; два и больше — разом, в потоках. Отказ `resolve` — наверх, как и по одному."""
    if len(names) < 2:
        return {n: list(resolve(n)) for n in names}
    with ThreadPoolExecutor(max_workers=min(len(names), _WORKERS), thread_name_prefix="awg-fw-allow") as pool:
        return {n: list(got) for n, got in zip(names, pool.map(resolve, names))}


def resolve_many(memory: Remembered, names: Sequence[str]) -> dict[str, list[str]]:
    """Адреса каждого имени в порядке `names`; повторы — одним запросом."""
    order = list(dict.fromkeys(names))
    got = memory.fresh(order)
    got.update(_at_once([n for n in order if n not in got], memory.resolve))
    return {n: got[n] for n in order}


__all__ = ["resolve_many"]
