"""person.py — человек на экране: владелец или держатель переданного устройства, именем-ссылкой на его Telegram.

Общее главной держателя, разделам устройств и «РФ-доступа»: одного человека все экраны зовут одинаково.
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.render.textfmt.base import tg_link


@dataclass(frozen=True)
class Person:
    """Сторона передачи: имя, номер в Telegram и короткое имя (аккаунта не известно — пусто)."""
    name: str
    tg_id: str
    handle: str


def link(who: Person) -> str:
    """Имя ссылкой на Telegram; аккаунта не известно — просто имя."""
    return tg_link(who.name, who.tg_id, who.handle)


__all__ = ["Person", "link"]
