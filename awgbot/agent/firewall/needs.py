"""needs.py — порты модуля firewall: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.proto.types import Port


class Sshd(Protocol):
    """Порт у firewall; привязка — `sshaccess` (`sshaccess/serves.py`, над `host.sshd_listening`). Порты sshd нужны в
    том же вызове, что собирает таблицу, — событием не снять. Роль без `sshaccess` своей таблицы не собирает."""

    def listening(self) -> list[Port] | None:
        """Порты, которые слушает sshd: пусто — sshd не запущен; `None` — узнать не удалось."""

    def changing(self) -> bool:
        """Идёт ли смена порта: расхождение таблицы и sshd на это время — не расхождение."""
