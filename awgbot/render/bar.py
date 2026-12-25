"""bar.py — слова панели под сообщением-местом: значок раздела, слово при нём, отметка текущего.

Подписи разделов — те же, что у прежних входов главных (`render/panel`): одно слово на раздел во всём боте. Пунктов
четыре — одни значки, иначе ряд не помещается; до трёх — со словом у того, кто назван в составе панели.
"""
from __future__ import annotations

from typing import Final

HOME: Final = "🏠"                    # главная — всегда значком, без слова
MAIN: Final = "Главная"               # она же первым шагом пути — словом
EXIT: Final = f"{HOME} {MAIN}"        # выход сообщения без панели: ключ, шаг гайда, «создано»
HERE: Final = "•"                     # текущий раздел — точкой вплотную к значку


def icon(label: str) -> str:
    """Значок подписи раздела — её первое слово."""
    return label.split(" ", 1)[0]


def name(label: str) -> str:
    """Подпись раздела без значка — шаг пути."""
    return label.split(" ", 1)[-1]


def item(label: str, *, word: bool, here: bool) -> str:
    return (HERE if here else "") + (label if word else icon(label))


__all__ = ["EXIT", "HERE", "HOME", "MAIN", "icon", "item", "name"]
