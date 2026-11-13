"""view.py — состояние гостевого экземпляра видом договора (`reserve.guest_state`).

Тело `guest_state` отдаёт словарь, как его прислал бот резерва (`state` локального канала), с именем
основы по умолчанию. Вид берёт из него ровно то, что читает первая строка главной гостя, и так же, как
её читали прежде: чего нет или что не того вида — пусто, а пустое строка главной уже умеет назвать
(«резерв», без момента, без причины). Ничего не пишет.
"""
from __future__ import annotations

from typing import Any, Mapping

from awgbot.agent.reserve.guest.model import GuestState

EMPTY = GuestState(name="", since="", reason="", primary="", return_mode="")


def _word(value: Any) -> str:
    return str(value or "")


def state(d: Mapping[str, Any]) -> GuestState:
    """Вид по словарю тела `guest_state`."""
    primary = d.get("primary")
    return GuestState(name=_word(d.get("name")), since=_word(d.get("since")), reason=_word(d.get("reason")),
                      primary=_word(primary.get("status")) if isinstance(primary, Mapping) else "",
                      return_mode=_word(d.get("return")))


__all__ = ["EMPTY", "state"]
