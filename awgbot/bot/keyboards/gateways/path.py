"""Кнопки «🔎 Проверить путь»: проверка заново и дверь в карточку шлюза, чей путь проверен."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render.gateways import path as words


def refresh() -> str:
    """«🔄» — та же кнопка, что открывает экран."""
    return ui.word(words.REFRESH, kb.do(kb.ROOT, kb.PATH))


def gateway(slot: int, label: str) -> str:
    """Имя шлюза — дверь в его карточку; `label` — простой текст."""
    return kb.word(label, kb.CARD, slot)


__all__ = ["gateway", "refresh"]
