"""sites.py — слова экрана «📋 Свои сайты»: счётчик и подсказка (адреса — кнопками «➖»), итог удаления."""
from __future__ import annotations

from typing import Final

from awgbot.render.rfaccess.terms import SITES
from awgbot.render.screen import head

ABOUT: Final = "Открываются с российского адреса"
EMPTY: Final = ("Тут пока пусто. Банки, госуслуги, маркетплейсы — уже в общем списке; добавляй те, что пишут "
                "«вы не из России».")
SHORT: Final = 60                        # адрес во всплывашке: всплывашка — до 200 знаков


def short(domain: str, limit: int = SHORT) -> str:
    return domain if len(domain) <= limit else domain[:limit - 1] + "…"


def text(n: int) -> str:
    if not n:
        return f"{head(SITES)}\n{EMPTY}"
    return f"{head(SITES, meta=[n])}\n{ABOUT}"


def removed(domain: str) -> str:
    return f"{short(domain)}: убран · применится в течение минуты"


__all__ = ["ABOUT", "EMPTY", "SHORT", "removed", "short", "text"]
