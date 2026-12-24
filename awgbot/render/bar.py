"""bar.py — слова панели под сообщением-местом: значок раздела, слово при нём, отметка текущего.

Подписи разделов — те же, что у прежних входов главных (`render/panel`): одно слово на раздел во всём боте. Пунктов
четыре — одни значки, иначе ряд не помещается; до трёх — со словом у того, кто назван в составе панели.
"""
from __future__ import annotations

from typing import Final

HOME: Final = "🏠"                    # главная — всегда значком, без слова
HERE: Final = "•"                     # текущий раздел — точкой вплотную к значку


def icon(label: str) -> str:
    """Значок подписи раздела — её первое слово."""
    return label.split(" ", 1)[0]


def item(label: str, *, word: bool, here: bool) -> str:
    return (HERE if here else "") + (label if word else icon(label))


__all__ = ["HERE", "HOME", "icon", "item"]
