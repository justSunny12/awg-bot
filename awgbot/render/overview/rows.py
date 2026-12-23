"""rows.py — общее всех обзорных экранов: записи списка — через пустую строку (у записи бывает вложенная строка
«└ …», пустая строка держит её при своей записи)."""
from __future__ import annotations

from typing import Final

SEP: Final = "\n\n"


__all__ = ["SEP"]
