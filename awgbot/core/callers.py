"""callers.py — кто на том конце локального сокета: правило юнитов живёт в
`awgbot.common.callers` (его же берут клиент службы хоста и сокет агента);
здесь — прежние имена для частей службы хоста."""
from __future__ import annotations

from awgbot.common.callers import FOREIGN, FOREIGN_UNITS, OPEN_UNITS, unit_class, unit_of

__all__ = ["FOREIGN", "FOREIGN_UNITS", "OPEN_UNITS", "unit_class", "unit_of"]
