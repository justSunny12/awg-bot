"""days.py — слова шага «на сколько дней продлеваем»: кому продлится и кому нет, приглашение ввести своё число."""
from __future__ import annotations

from typing import Sequence

from awgbot.render.broadcast.announcement import Row, names
from awgbot.render.screen import head


def prompt(extended: Sequence[Row], unlimited: Sequence[Row], bot: str) -> str:
    """«📢 Продление подписки: [Ксюша], [Петя]» ⏎ «Без продления (∞): [Вечный]» ⏎ ⏎ «На сколько дней продлеваем?»."""
    lines = [head("📢 Продление подписки", value=names(extended, bot))]
    if unlimited:
        lines.append(f"Без продления (∞): {names(unlimited, bot)}")
    lines += ["", "На сколько дней продлеваем?"]
    return "\n".join(lines)


def preset(days: int) -> str:
    return f"{days} дн."


def other(hi: int) -> str:
    return head("✏️ Продление, дней", meta=[f"1–{hi}"]) + "\n\nПришли число"


def bad(hi: int) -> str:
    return f"⚠️ Число дней — от 1 до {hi}, попробуй ещё раз"


__all__ = ["bad", "other", "preset", "prompt"]
