"""Кодеки договоров продукта — один раз на процесс прогона.

Диспетчер агента и заглушки `Link.of` строят `MethodCodec` каждого метода договора заново: у продукта это один раз на
процесс, а стенд бота поднимает обоих в каждом тесте — сотни кодеков на тест, пятая часть его времени. Кодек — чистая
функция подписи метода и имени модуля: после постройки он только читается, состояние теста в него не попадает.

Помнится только метод договора продукта: договор, объявленный самим тестом, строится каждый раз — и его отказ
(`SchemaError`) виден каждый раз, и процесс не держит чужих тестов.
"""
from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from awgbot.proto import client, dispatch
from awgbot.proto.codec import MethodCodec


@functools.cache
def _kept(fn: Callable[..., Any], owner: str) -> MethodCodec:
    return MethodCodec(fn, owner=owner)


def once(fn: Callable[..., Any], *, owner: str = "") -> MethodCodec:
    """`MethodCodec(fn, owner=owner)`; у метода договора продукта — тот же, что в прошлый раз."""
    ours = fn.__module__.startswith("awgbot.") and "<locals>" not in fn.__qualname__
    return _kept(fn, owner) if ours else MethodCodec(fn, owner=owner)


def share(setattr_: Callable[[object, str, object], None]) -> None:
    """Диспетчер и заглушки клиента берут кодек через `once`; `setattr_` — `monkeypatch.setattr`."""
    for module in (dispatch, client):
        setattr_(module, "MethodCodec", once)


__all__ = ["once", "share"]
