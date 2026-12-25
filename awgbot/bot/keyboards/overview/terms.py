"""Данные входов раздела, общие обзору и экрану профиля под ним: обзор — шаг пути над экраном профиля, экран профиля —
дверь строки обзора."""
from __future__ import annotations

from typing import Final

# обзоры: действие `Menu` и оно же имя списка у листания и памяти страниц
TRAFFIC: Final = "traffic"
MIGRATION: Final = "migration"
# экраны профиля: действие `ClientCB`
TRAFFIC_OF: Final = "traffic"
MIGRATION_OF: Final = "mig"


__all__ = ["MIGRATION", "MIGRATION_OF", "TRAFFIC", "TRAFFIC_OF"]
