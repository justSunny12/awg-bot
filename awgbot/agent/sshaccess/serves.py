"""serves.py — исполнение порта, который модуль sshaccess ставит нижнему.

- `Sshd` — порт `firewall.Sshd`: порты, которые слушает sshd (`host.sshd_listening` через `port()`
  этого модуля), — постоянному правилу входа из туннеля. Пусто — sshd не запущен; узнать не удалось —
  `None` (таблица держит порты правила, принятые прежде). `changing` — идёт ли принятая смена порта
  (`port().change`).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.sshaccess.api import Api
from awgbot.proto.types import Port


class Sshd:
    def __init__(self, sshaccess: Api) -> None:
        self._api: Final = sshaccess

    def listening(self) -> list[Port] | None:
        fact = self._api.port()
        if fact.sshd == "unknown":
            return None
        return list(fact.listening)

    def changing(self) -> bool:
        """Идёт ли принятая смена порта: расхождение таблицы и sshd на это время — не расхождение."""
        return self._api.port().change is not None


__all__ = ["Sshd"]
