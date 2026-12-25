"""moving.py — можно ли сейчас начать переезд: экраны, которые его предлагают, говорят причину заранее, а не отказом."""
from __future__ import annotations

from awgbot.agent.migration.model import Generation, MigrationState
from awgbot.render import migration as words


def blocked(state: MigrationState, generation: Generation | None) -> str:
    """Причина простым текстом; пусто — можно. `generation` не прочиталось (`None`) — переезд, начатый сменой ядра,
    назван просто идущим."""
    if state.stage == "running":
        aim = None if generation is None else generation.aim
        return words.blocked("generation", int(aim)) if aim else words.blocked("running")
    if state.stage != "off":
        return words.blocked(state.stage)
    return words.blocked("restart") if state.restart is not None else ""


__all__ = ["blocked"]
