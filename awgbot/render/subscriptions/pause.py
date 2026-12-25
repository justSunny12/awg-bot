"""pause.py — слова паузы подписки пользователем: слои выбора числа дней и ввода своего, всплывашка, отказы и аварийный код.

Сколько дней доступно и до какого момента встала пауза — ответы агента. Предупреждение «бот станет недоступен»
стоит, только пока выйти письмом нельзя.
"""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail
from awgbot.render.textfmt.base import _e
from awgbot.render.units import plural_ru
from awgbot.render.words import days as n_days

TELEGRAM_RISK: Final = ("⚠️ Если Telegram у тебя открывается только через этот VPN — бот станет недоступен, "
                        "и снять паузу будет нечем")
EXPIRED: Final = "Подписка истекла — пауза недоступна"
NO_DAYS: Final = "Приостановка недоступна: нет накопленных дней"
NO_DAYS_YEAR: Final = "Дней паузы нет — счёт пополнится при продлении подписки"
UNAVAILABLE: Final = "Пауза сейчас недоступна"
CODE_FAILED: Final = fail("Аварийный код не выпущен — снять паузу письмом не получится. Если Telegram у тебя "
                          "открывается только через этот VPN, сними паузу сейчас")


def preset(days: int) -> str:
    """Подпись кнопки: «7 дн.»."""
    return f"{days} дн."


def ask(available: int, *, by_mail: bool) -> str:
    """Слой выбора: «На сколько дней?» и цена выбора; `by_mail` — выйти из паузы можно и письмом."""
    lines = [f"⏸️ <b>Пауза</b> — на сколько дней? · доступно {available} дн.",
             "VPN выключится, а срок подписки сдвинется на дни паузы. "
             "Снимешь раньше — неизрасходованные дни вернутся на счёт"]
    return "".join(map(rich.para, lines if by_mail else [*lines, TELEGRAM_RISK]))


def number(available: int) -> tuple[str, ...]:
    """Слой ввода своего числа дней."""
    return rich.para(f"✏️ <b>Пауза</b> · доступно {available} дн."), rich.para(f"Пришли число дней, от 1 до {available}")


def bad_days(available: int) -> str:
    return f"Нужно целое число от 1 до {available}"


def paused(days: int) -> str:
    """Всплывашкой."""
    return f"Подписка на паузе: {days} дн."


def no_days(month_days: int, year_days: int) -> str:
    """Дней на счету нет — откуда они берутся."""
    return (f"{UNAVAILABLE}: на счету нет дней. Годовая подписка даёт {n_days(year_days)} за период, ежемесячная — по "
            f"{month_days} {plural_ru(month_days, 'день', 'дня', 'дней')} за каждое своевременное продление")


def emergency_code(address: str, code: str) -> str:
    """Куда и с каким кодом писать, если бот недоступен."""
    return (f"🆘 Если потеряешь доступ к боту — отправь письмо на <code>{_e(address)}</code> с темой "
            f"<code>{_e(code)}</code>: пауза снимется сама. Код одноразовый. Сохрани адрес и код в заметках")


__all__ = ["CODE_FAILED", "EXPIRED", "NO_DAYS", "NO_DAYS_YEAR", "TELEGRAM_RISK", "UNAVAILABLE", "ask", "bad_days",
           "emergency_code", "no_days", "number", "paused", "preset"]
