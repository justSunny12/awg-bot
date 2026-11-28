"""needs.py — порты модуля notify.mail: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol


class Egress(Protocol):
    """Порт: есть ли смысл слать письмо сейчас. Исполнение на шлюзе — `gw/mon/serves.py::Egress`
    (живая проба к целям `app.gateway.egress_targets`, ≤ 3 с), на сервере —
    `mail/serves.py::Always`. Почему порт, а не чтение: `notify.mail` ниже всех модулей шлюза, а
    ответ нужен в момент письма."""

    def ready(self) -> bool:
        """`True` — слать; `False` — выхода наружу нет, письмо не пробуется."""
