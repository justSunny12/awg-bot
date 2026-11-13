"""Сторона резерва на шлюзе для тестов — без объекта сервисов прежнего слоя.

`side()` — `GwReserve` над теми же исполнителями портов, что даёт сборка прежнего
слоя (скрипт линка к резерву, зонды кворума, обвязка, запись у авторитетного
сервера, разрешение имени, файлы состояния): подмена их функций в тесте доходит
до тел, как у объекта сервисов. Соседа (обход Telegram через резерв) и очереди
событий у такой стороны нет: такт соседа пуст, события пишутся в `events.emitted`
и `events.withdrawn`. Любой порт заменяется именем: `side(link=мой_линк)`.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from awgbot.agent.gw.reserve.ops import GwReserve


class Events:
    """Очередь событий — записью: что выпущено и какие нити сняты."""

    def __init__(self) -> None:
        self.emitted: list[tuple[str, str, dict[str, Any]]] = []
        self.withdrawn: list[str] = []

    def emit(self, kind: str, variant: str = "", fields: Any = None) -> None:
        self.emitted.append((kind, variant, dict(fields or {})))

    def withdraw(self, thread: str) -> int:
        self.withdrawn.append(thread)
        return 0


class NoTgVia:
    """Обхода Telegram через резерв у стороны нет: его такт пуст."""

    def reserve_tgvia_tick(self, now: float | None = None) -> list[tuple[Any, ...]]:
        return []


def side(*, rsv_store: Path | None = None, quo_store: Path | None = None, events: Any = None,
         **ports: Any) -> GwReserve:
    """Сторона резерва над исполнителями прежнего слоя; `rsv_store`, `quo_store` — файлы
    `reserve.json` и `quorum.json` этой стороны (не названы — пути установки)."""
    from awgbot.domain.gateway import agentports_reserve
    base = dataclasses.replace(agentports_reserve.ports(NoTgVia()), **ports)
    out = GwReserve(ports=base, events=events if events is not None else Events())
    if rsv_store is not None:
        out._RSV_STORE = rsv_store
    if quo_store is not None:
        out._QUO_STORE = quo_store
    return out
