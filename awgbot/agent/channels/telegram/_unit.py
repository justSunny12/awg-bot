"""_unit.py — включён ли юнит части бота на автозагрузку."""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.channels.telegram._host import Host, Refused, Unsure

log = logging.getLogger("awgbot.agent.telegram")

_UNSURE: Final[dict[Unsure, str]] = {"silent": "systemd не ответил", "strange": "слово systemd вне перечня"}


class Sense:
    def __init__(self, host: Host) -> None:
        self._host: Final = host

    def enabled(self) -> bool | None:
        """Включён ли юнит части бота; не узнать — `None` (не «нет»), строка журнала при отказе."""
        try:
            got = self._host.adapter_enabled()
        except Refused as e:
            why = f"служба хоста: {e}"
        else:
            if isinstance(got, bool):
                return got
            why = _UNSURE[got]
        log.warning("адаптер Telegram: включён ли юнит части бота — не узнать (%s)", why)
        return None


__all__ = ["Sense"]
