"""migration.py — переезд профилей: чтения у агента, сборка вида для текстов — здесь.

Тексты переезда читают итоги и списки в прежнем виде: имена — строками «профиль — устройство»
(итог включения, подтверждение и итог завершения, снимки «и ещё N»), списки экранов —
парами (профиль, устройство), итог включения — полями `born`, `already`, `cohort_devices`,
`cohort_clients`, `failed`, `started`. Здесь они собираются из ответов договора переезда, и текст
печатает прежние байты.

Обходы агента. Экран рычага — одна пачка: состояние рычага и то, что экран показывает (что
произойдёт при включении, кто не переехал, кто переехал до отмены, что произойдёт при
завершении, сколько уже переехало). Состояние решает, к месту ли нажатие: кнопка со старого
сообщения не должна делать то, чего экран уже не предлагает.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from awgbot.agent.migration.model import DeviceName, MigrationState, Started


def available(state: MigrationState) -> bool:
    """Переезд настроен: второй интерфейс поднят (идёт он или нет)."""
    return state.stage != "off"


def running(state: MigrationState) -> bool:
    return state.stage == "running"


def joined(names: list[DeviceName]) -> list[str]:
    """Имена так, как их показывают итоги и снимки: «профиль — устройство»."""
    return [f"{n.profile} — {n.device}" for n in names]


def pairs(names: list[DeviceName]) -> list[tuple[str, str]]:
    """Имена так, как их листают экраны «кто не переехал» и «переехали до отмены»."""
    return [(n.profile, n.device) for n in names]


@dataclass(frozen=True)
class StartView:
    """Итог включения полями с прежними именами (см. шапку)."""
    started: bool
    born: int
    already: int
    cohort_devices: int
    cohort_clients: int
    failed: list[str] = field(default_factory=list)


def start_view(res: Started) -> StartView:
    return StartView(started=bool(res.started), born=int(res.born), already=int(res.already),
                     cohort_devices=int(res.devices), cohort_clients=int(res.profiles), failed=joined(list(res.failed)))


async def with_state(agent: Any, *calls: Any) -> tuple[MigrationState, list[Any]]:
    """Состояние рычага и чтения экрана — одной пачкой."""
    got = await agent.batch(agent.migration.state.call(), *calls)
    return got[0], list(got[1:])


async def lever(agent: Any) -> MigrationState:
    found: MigrationState = await agent.migration.state()
    return found


async def dropped(agent: Any) -> tuple[bool, list[str]]:
    """(идёт ли переезд, кто потеряет связь при завершении) — одной пачкой."""
    state, (preview,) = await with_state(agent, agent.migration.finish_preview.call())
    return running(state), joined(list(preview.dropped))


__all__ = ["StartView", "available", "dropped", "joined", "lever", "pairs", "running", "start_view", "with_state"]
