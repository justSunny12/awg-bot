"""needs.py — порты модуля notify.mail: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol


class Egress(Protocol):
    """Порт: есть ли смысл слать письмо сейчас. Исполнение на сервере — `mail/serves.py::Always`."""

    def ready(self) -> bool:
        """`True` — слать; `False` — выхода наружу нет, письмо не пробуется."""
