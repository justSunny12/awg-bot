"""service.py — данные экрана «🔧 Сервис» из ответов агента: строка переезда профилей.

Экран и его клавиатура читают переезд в прежнем виде — словарём `state` / `progress` /
`available` / `orphans`, который прежде собирал прежний слой одним вызовом. Здесь он
собирается одной пачкой чтений модуля переезда: состояние, готовность по составу и
двойники, пережившие отмену. Чего в договоре нет полем, выводится из ответа: «переезд
идёт» — стадия `running` (прежнее слово состояния — «running», не идёт — пусто),
«переезд настроен» — стадия не `off` (второй интерфейс и его подсеть заданы). Готовность
идёт экрану только пока переезд идёт, число двойников — только пока не идёт, как прежде.

«🔁 Перезапуск AWG» сервера — действие модуля здоровья (`restart_awg`): сверку метки старта и
блокировок после перезапуска делает его тело. Раздел целиком над клиентом агента — `section`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from awgbot.bot.texts.refusals import health as health_words
from awgbot.proto.errors import ApiError

RUNNING: Final = "running"
HEALTH: Final = "health"                       # модуль здоровья у клиента агента (у шлюза его на проводе нет)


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


def restarts_awg(agent: Any) -> bool:
    """У клиента агента есть модуль здоровья: перезапуск AWG — его действием."""
    return agent is not None and HEALTH in getattr(agent, "modules", ())


async def restart_awg(agent: Any) -> tuple[bool, str]:
    """Перезапустить службу AWG от нажавшего: (ок, причина отказа). Отказ модуля — не перезапущено,
    причина — ответ службы хоста (как у прежней обёртки: любой отказ модуля — итогом, не сбоем)."""
    try:
        await agent.health.restart_awg()
    except ApiError as e:
        return False, health_words.restart_why(e.data)
    return True, ""


async def section(agent: Any) -> tuple[str, Any]:
    """(текст, клавиатура) раздела «🔧 Сервис» сервера над одним клиентом агента — возврат с итогом
    экранов, которые к прежнему слою не ходят (смена ключей линка, токен бота шлюза)."""
    from awgbot.bot import sections                       # разделы читают этот модуль: импорт — в вызове
    from awgbot.bot.roles import MAIN
    from awgbot.bot.sections.svc import ID
    parts: tuple[str, Any] = await sections.screen(ID, MAIN, agent)
    return parts


__all__ = ["HEALTH", "MigrationProgress", "RUNNING", "migration", "restart_awg", "restarts_awg", "section"]
