"""changes.py — слова экрана «что нового в доступной версии»: переход с версии на версию хвостом пути, список изменений,
почему сейчас не обновиться."""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.updates import TG_LIMIT, changelog_lines, changelog_link
from awgbot.render.words import ver

NAME: Final = "Обновление"
INSTALL: Final = "⬆️ Обновить"
MOVING: Final = "идёт переезд профилей на новое ядро — сначала заверши его"
_ROOM: Final = 600                      # знаков на путь, отказ и кнопку


def versions(now: str, target: str) -> str:
    return f"{ver(now)} → {ver(target)}"


def body(text: str, tag: str, repo: str) -> str:
    """Список изменений; у выпуска его нет — ссылка на страницу выпуска."""
    return rich.para(*(changelog_lines(text, TG_LIMIT - _ROOM, tag, repo) or [changelog_link(tag, repo)]))


def blocked(tag: str, why: str) -> str:
    return rich.para(f"⛔ Обновление до {ver(tag)} сейчас недоступно: {why}")


__all__ = ["INSTALL", "MOVING", "NAME", "blocked", "body", "versions"]
