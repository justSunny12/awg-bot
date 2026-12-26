"""phrase.py — слова ключевой фразы копий: строка «💾 Бэкапы» и ввод в два шага над ним. Фразы в словах нет никогда:
её не показывают обратно."""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt import rich

PHRASE: Final = "🔐 Ключевая фраза"
PHRASE_SET: Final = "задана"
SET_PHRASE: Final = "🔑 Задать ключевую фразу"

AGAIN: Final = (rich.para("🔐 <b>Ключевая фраза ещё раз</b>"), rich.para("Повтори её — так исключим опечатку"))
MISMATCH: Final = "Фразы не совпали — начнём заново"
TEXT_ONLY: Final = "Нужен текст — пришли фразу сообщением"
LONG: Final = "Фраза слишком длинная — пришли короче"


def ask(least: int) -> tuple[str, ...]:
    """Первый шаг: `least` — сколько знаков не меньше."""
    return (rich.para("🔐 <b>Ключевая фраза</b>"),
            rich.para(f"Пришли фразу не короче {least} знаков — сообщение удалю сразу. Храни её вне сервера"))


def short(least: int) -> str:
    return f"Фраза короче {least} знаков — пришли другую"


__all__ = ["AGAIN", "LONG", "MISMATCH", "PHRASE", "PHRASE_SET", "SET_PHRASE", "TEXT_ONLY", "ask", "short"]
