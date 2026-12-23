"""traffic.py — слова «📊 Трафик за месяц»: шапка с итогом сервера, строки трафика через шлюзы под ней, запись
профиля.

«Вне профилей» — от 0,01 ГБ: меньшее — шум счётчиков (разница итога сервера и суммы устройств), строкой его не
показываем.
"""
from __future__ import annotations

from typing import Final

from awgbot.render.clock import Clock
from awgbot.render.overview import month
from awgbot.render.screen import head
from awgbot.render.textfmt.base import sub_line
from awgbot.render.units import volume

OUTSIDE_MIN: Final = 10737418                   # 0,01 ГБ в байтах


def header(clock: Clock, rx: int, tx: int, label: str, rf_rx: int, rf_tx: int, outside: int) -> str:
    """Шапка с итогом и, под ней, трафиком через шлюзы и «вне профилей» — на каждой странице."""
    lines = [head(month.title(clock), meta=[label], value=month.total(rx, tx))]
    if int(rf_rx) + int(rf_tx) > 0 or outside >= OUTSIDE_MIN:
        lines.append(month.rf(rf_rx, rf_tx, arrows=True))
    if outside >= OUTSIDE_MIN:
        lines.append(sub_line(f"🧐 Из них вне профилей: {volume(outside)} — удалённые устройства и первые минуты новых"))
    return "\n".join(lines)


def row(who: str, rx: int, tx: int, rf_rx: int, rf_tx: int) -> str:
    """«👤 Ксюша: 4,2 ГБ (↑3,5 ↓0,7)» и под ней трафик через шлюзы, если он был; `who` — готовая разметка."""
    line = f"👤 {who}: {month.flow(rx, tx)}"
    return line + ("\n" + month.rf(rf_rx, rf_tx, arrows=False) if int(rf_rx) + int(rf_tx) > 0 else "")


__all__ = ["OUTSIDE_MIN", "header", "row"]
