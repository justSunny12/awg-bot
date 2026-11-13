"""accessmemo.py — короткая память прежнего слоя о том, кто администратор.

Номер основного аккаунта администратора (его отдаёт поставщик настроек) и перечень его аккаунтов
прежний слой спрашивает у идентичности на каждом шагу; ответ держится короткий срок
и забывается, как только точка модуля прав говорит «состав доступа изменился» —
то есть с любой записью в базу. Подписка — при создании памяти: память живёт, пока
жив её модуль.

Сбрасывают память из любого потока (коммит базы — из рабочего): правка — одна замена
значения, замка нет.
"""
from __future__ import annotations

import time
from typing import Any

from awgbot.agent.access import api as access_api

TTL_SECONDS = 15.0
MISS: Any = object()                       # ответ `get`, когда значения нет или его срок вышел


class Memo:
    """Одно значение на короткий срок."""

    def __init__(self) -> None:
        self._hit: tuple[float, Any] | None = None
        access_api.changes().subscribe(self._changed)

    def get(self) -> Any:
        hit = self._hit
        if hit is None or hit[0] < time.monotonic():
            return MISS
        return hit[1]

    def put(self, value: Any) -> None:
        self._hit = (time.monotonic() + TTL_SECONDS, value)

    def drop(self) -> None:
        self._hit = None

    def _changed(self, _actor: str | None = None) -> None:
        self.drop()
