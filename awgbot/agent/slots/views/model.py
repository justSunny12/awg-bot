"""model.py — вид экрана «🛰 Шлюзы» модуля slots: строки всех слотов и новые слоты в сопряжении.

Строка слота — та же, что у карточки слота (`Row`); новый слот в сопряжении строки в базе ещё не
имеет — у него только номер, имя из заявки и то, чего ждёт сопряжение. Поля — те, что показывают
экран и его кнопки, под теми же именами.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.agent.slots.model import Name, Row, SlotId, When
from awgbot.proto.types import Max


@dataclass(frozen=True)
class JoinNew:
    """Новый слот в сопряжении: `join` — номер заявки для кнопки «⬅️ Не подключать» (пусто — у
    записи заявки его нет); `state`, `until` — чего ждёт сопряжение и до какого момента."""
    slot: SlotId
    name: Name
    join: Annotated[str, Max(16)]
    state: Literal["waiting", "code", "replace"]
    until: When


@dataclass(frozen=True)
class Overview:
    """Слоты для экрана «🛰 Шлюзы»: строки слотов (предпочтительный первым, затем по номеру) и
    новые слоты в сопряжении."""
    rows: list[Row]
    joins: list[JoinNew]


__all__ = ["JoinNew", "Overview"]
