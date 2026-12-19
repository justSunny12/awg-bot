"""catalog — опись форм 4.2.0: что программа знает в её данных. Источник — код тега `v4.2.0`; что куда идёт — не здесь."""
from __future__ import annotations

from typing import Literal

# роль установки: сервер или шлюз
Role = Literal["server", "gateway"]
