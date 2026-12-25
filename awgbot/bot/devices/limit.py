"""limit.py — отказ предела трафика устройства «выше предела профиля-владельца»: предел профиля — нынешний, из отказа
(его могли понизить, пока человек выбирал)."""
from __future__ import annotations

from awgbot.agent.traffic.model import OVER_PROFILE
from awgbot.bot import errors
from awgbot.proto.errors import RemoteError
from awgbot.render.devices import creation
from awgbot.render.textfmt.atoms import fail


def cap(e: RemoteError) -> int | None:
    """Предел профиля, байт; иной отказ — `None`."""
    return int(str(e.data["limit"])) if errors.why(e) == OVER_PROFILE else None


def over(e: RemoteError) -> str | None:
    """«⚠️ Не больше … — лимита профиля»; иной отказ — `None`."""
    limit = cap(e)
    return None if limit is None else fail(creation.over(limit))


__all__ = ["cap", "over"]
