"""Экраны шлюзов над подставным агентом — стенд настроек (`tests5/bot/settings/_stand.py`) с модулями шлюзов: слоты и доступ
через них. Модули агента самого шлюза добавляет файл экрана: `stand(sockdir, served={…}, answers={…})`.

    async with stand(sockdir) as h:
        await h.press(GwSlotCB(action="card", slot=1))
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": "no_slot"})  # шлюз сняли
        assert relayed(h) == [("firewall.filter", 1)]                       # что ушло агенту шлюза и какому

Вызов с адресатом исполняют те же подставные модули: какому слоту он ушёл, помнит агент (`relayed`).
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Mapping
from types import MappingProxyType
from typing import Any

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active, Engine, SlotHealth
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from tests5.bot.settings import _stand as base
from tests5.bot.settings._stand import MID, UID, Held

AT = "2026-11-01T11:58:00+00:00"
ORION = Slot(id=1, device=11, name="Орион", label="", link="awg-link-gw", lan_mode=False, lan_subnets=[], replacing=False,
             usable=True, created_at=AT)
VEGA = Slot(id=2, device=12, name="Вега", label="дача", link="awg-link-gw2", lan_mode=False, lan_subnets=[], replacing=False,
            usable=True, created_at=AT)
WORKING = Engine(provisioned=True, awake=True, enabled=True, working=True, why=None, layer=None, net=None, passing=True)
CARRYING = Active(slot=1, switched_at=None, hold=None)
ALIVE = tuple(SlotHealth(slot=n, standing="alive", verdict="ok", bad_for=0, down_since=None, up_streak=9, stable=True)
              for n in (1, 2))
SERVED: dict[str, tuple[type, tuple[str, ...]]] = {
    "slots": (slots_api.Api, ("list", "get")),
    "routing": (routing_api.Api, ("engine", "active", "slots", "doctor")),
}
ANSWERS: dict[str, dict[str, Any]] = {
    "slots": {"list": [ORION, VEGA]},
    "routing": {"engine": WORKING, "active": CARRYING, "slots": list(ALIVE)},
}
_NONE: Mapping[str, Any] = MappingProxyType({})


@contextlib.asynccontextmanager
async def stand(sockdir: str, *, served: Mapping[str, tuple[type, tuple[str, ...]]] = _NONE,
                answers: Mapping[str, Mapping[str, Any]] = _NONE, **stored: str) -> AsyncIterator[Held]:
    """`served`, `answers` — сверх здешних; у названного и там, и здесь модуля операции и ответы складываются."""
    ops = {name: (api, tuple(dict.fromkeys((*SERVED.get(name, (api, ()))[1], *more)))) for name, (api, more) in served.items()}
    said = {name: {**ANSWERS.get(name, {}), **answers.get(name, {})} for name in (*ANSWERS, *answers)}
    async with base.stand(sockdir, served={**SERVED, **ops}, answers=said, **stored) as h:
        if "get" not in said["slots"]:
            rows = {int(s.id): s for s in said["slots"]["list"]}
            h.modules["slots"].answer_with("get", lambda slot: rows[int(slot)])
        yield h


def relayed(h: Held) -> list[tuple[str, int | None]]:
    """Вызовы, ушедшие агенту шлюза: операция и слот, по порядку."""
    return [one for sent in h.s.agent.targets for one in sent]


__all__ = ["ALIVE", "ANSWERS", "AT", "CARRYING", "Held", "MID", "ORION", "SERVED", "UID", "VEGA", "WORKING", "relayed", "stand"]
