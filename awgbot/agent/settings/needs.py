"""needs.py — порты модуля settings: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.settings.model import Key, Text


class Owners(Protocol):
    """Порт: владельцы ключей — их проверки и реакции. Исполнение — `settings/serves.py::Owners`
    над тем, что модули роли назвали сборке (`Built.setting_checks`, `Built.setting_reacts`);
    привязку ставит сборка после создания всех модулей. Почему порт, а не `wake`: проверка нужна
    до записи, в том же вызове."""

    def checked(self, key: Key, text: Text) -> object | None:
        """Значение для файла по проверке владельца; проверки у ключа нет — `None` (тогда — по
        объявлению). Не прошло — `ApiError` владельца (`invalid{why}` либо `failed{why}`)."""

    def changed(self, key: Key) -> None:
        """Ключ изменился (записью `set`/`kept_put` или правкой файла руками): реакция владельца,
        если она есть. Отказ реакции — строка журнала, запись не отменяется."""
