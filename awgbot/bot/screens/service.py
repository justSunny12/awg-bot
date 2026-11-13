"""service.py — данные экрана «🔧 Сервис» из ответов агента: строка переезда профилей.

Экран и его клавиатура читают переезд в прежнем виде — словарём `state` / `progress` /
`available` / `orphans`, который прежде собирал прежний слой одним вызовом. Здесь он
собирается одной пачкой чтений модуля переезда: состояние, готовность по составу и
двойники, пережившие отмену. Чего в договоре нет полем, выводится из ответа: «переезд
идёт» — стадия `running` (прежнее слово состояния — «running», не идёт — пусто),
«переезд настроен» — стадия не `off` (второй интерфейс и его подсеть заданы). Готовность
идёт экрану только пока переезд идёт, число двойников — только пока не идёт, как прежде.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

RUNNING: Final = "running"


@dataclass(frozen=True)
class MigrationProgress:
    """Готовность переезда прежними именами полей (`texts.migration_counts`)."""
    clients_done: int
    clients_total: int
    devices_done: int
    devices_total: int
    complete: bool


async def migration(agent: Any) -> dict[str, Any]:
    """Строка переезда «🔧 Сервис» прежнего вида — одна пачка чтений модуля переезда."""
    state, progress, orphans = await agent.batch(agent.migration.state.call(), agent.migration.progress.call(),
                                                 agent.migration.orphans.call())
    running = state.stage == RUNNING
    shown = MigrationProgress(clients_done=progress.profiles_done, clients_total=progress.profiles_total,
                              devices_done=progress.devices_done, devices_total=progress.devices_total,
                              complete=progress.complete)
    return {"state": RUNNING if running else "", "available": state.stage != "off",
            "progress": shown if running else None, "orphans": 0 if running else len(orphans)}


__all__ = ["MigrationProgress", "RUNNING", "migration"]
