"""_kit.py — общее у частей модуля шлюза, перенесённых из прежнего агента как есть.

Журнал — тот же, что у прежнего агента шлюза: строки и имя журнала не меняются.
Состояние части пишут в базу прежнего слоя — ту же, что у прежнего агента
(ключи, форма значений, «то же значение не пишется» — её правила): модуль берёт
её у сборки при каждом обращении, тесты и прежние места подменяют её на экземпляре.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, ContextManager, Protocol

log = logging.getLogger("awgbot.gateway")

Rec = dict[str, Any]


class Db(Protocol):
    """Состояние «ключ → строка» базы прежнего слоя."""

    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> object: ...

    def get_state_json(self, key: str, default: Any) -> Any: ...

    def transaction(self) -> ContextManager[None]: ...


DbOf = Callable[[], Db]
