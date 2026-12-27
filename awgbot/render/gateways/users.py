"""users.py — слова «👥 Кому доступен РФ-доступ»: строка профиля с его разрешением, ряд «всем», вопрос
перед «Запретить всем» и исходы.

Администратора в списке нет: ему доступ разрешён всегда, и об этом — строка над списком. Имя профиля дал человек —
на экране оно экранировано, во всплывашке (простой текст) — как есть.
"""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e, num
from awgbot.render.units import plural_ru

TITLE: Final = "👥 Кому доступен РФ-доступ"
OFF_LINE: Final = "РФ-доступ выключен — разрешать нечего, пока он не включён"
YOU: Final = "Тебе доступен всегда"
NOBODY: Final = "Профилей пока нет"
ALLOWED: Final = "✅ разрешён"
DENIED: Final = "☑️ нет"
ALLOW: Final = "разрешить"
DENY: Final = "запретить"
ALL_ON: Final = "✅ Разрешить всем"
ALL_OFF: Final = "☑️ Запретить всем"
DENY_YES: Final = "Запретить"


def _done(on: bool) -> str:
    return "разрешён" if on else "запрещён"


def cell(name: str) -> str:
    """Подпись строки профиля — она же подпись подсветки (HTML)."""
    return f"👤 {_e(name)}"


def state(allowed: bool, verb: str) -> str:
    """Разрешение профиля и слово-кнопка, которое его сменит."""
    return f"{ALLOWED if allowed else DENIED} · {verb}"


def said(name: str, on: bool) -> str:
    """Всплывашка касания — простой текст: имя как есть."""
    return f"{name}: РФ-доступ {_done(on)}"


def said_all(on: bool) -> str:
    return f"РФ-доступ {_done(on)} всем"


def ask_deny(n: int) -> tuple[str, ...]:
    """Вопрос перед «Запретить всем»: у скольких профилей доступ пропадёт; кому он был разрешён, нигде не остаётся."""
    return (rich.para("☑️ <b>Запретить РФ-доступ всем?</b>"),
            rich.para(f"Сейчас он разрешён {num(n)} {plural_ru(n, 'профилю', 'профилям', 'профилям')}. Кому — бот не запомнит: "
                      "возвращать придётся по одному или сразу всем"))


def partly(on: bool, done: int, total: int) -> str:
    """«Всем» пачками: первые записаны, а следующая не подтвердилась — отказ или ответа нет; что стоит, видно по
    перечитанному списку."""
    return (f"РФ-доступ {_done(on)} не всем: записано для {done} "
            f"{plural_ru(done, 'профиля', 'профилей', 'профилей')} из {total}, остальное не подтвердилось")


__all__ = ["ALLOW", "ALLOWED", "ALL_OFF", "ALL_ON", "DENIED", "DENY", "DENY_YES", "NOBODY", "OFF_LINE", "TITLE", "YOU", "ask_deny",
           "cell", "partly", "said", "said_all", "state"]
