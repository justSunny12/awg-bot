"""traffic_of.py — слова трафика профиля за месяц: шапка с итогом профиля и его именем, трафик через шлюзы под
ней, запись устройства со значком состояния."""
from __future__ import annotations

from awgbot.render.clock import Clock
from awgbot.render.overview import month
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e


def header(clock: Clock, rx: int, tx: int, who: str, label: str, rf_rx: int, rf_tx: int) -> str:
    """«📊 Трафик за сентябрь: 4,2 ГБ (↑3,5 ↓0,7) · профиль Ксюша»; `who` — готовая разметка."""
    top = head(month.title(clock), meta=[f"профиль {who}", label], value=month.total(rx, tx))
    return top + ("\n" + month.rf(rf_rx, rf_tx, arrows=True) if int(rf_rx) + int(rf_tx) > 0 else "")


def row(icon: str, name: str, rx: int, tx: int, rf_rx: int, rf_tx: int) -> str:
    """«🟢 Телефон: 3,6 ГБ (↑3 ↓0,6)» и под ней трафик через шлюзы, если он был."""
    line = f"{icon} {_e(name)}: {month.flow(rx, tx)}"
    return line + ("\n" + month.rf(rf_rx, rf_tx, arrows=False) if int(rf_rx) + int(rf_tx) > 0 else "")


__all__ = ["header", "row"]
