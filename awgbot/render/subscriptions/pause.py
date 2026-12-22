"""pause.py — слова паузы подписки пользователем: выбор числа дней, ввод своего числа, итог, отказы и аварийный код.

Сколько дней доступно и до какого момента встала пауза — ответы агента. Предупреждение «бот станет недоступен»
стоит, только пока выйти письмом нельзя.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.screen import head
from awgbot.render.subscriptions.terms import PAUSE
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
    """«На сколько дней?» и цена выбора; `by_mail` — выйти из паузы можно и письмом."""
    lines = [f"{head(PAUSE)} — на сколько дней? · доступно {available} дн.",
             "VPN выключится, а срок подписки сдвинется на дни паузы. "
             "Снимешь раньше — неизрасходованные дни вернутся на счёт"]
    return "\n".join(lines if by_mail else [*lines, TELEGRAM_RISK])


def other(available: int) -> str:
    """Приглашение прислать своё число дней."""
    return f"{head('✏️ Пауза')} · доступно {available} дн.\n\nПришли число дней, от 1 до {available}"


def bad_days(available: int) -> str:
    return fail(f"Нужно целое число от 1 до {available}")


def paused_toast(days: int) -> str:
    return f"Пауза: {days} дн."


def paused_note(clock: Clock, until: Moment) -> str:
    """Итог первой строкой экрана подписки."""
    return f"✅ Подписка на паузе до {clock.dt(until)}"


def no_days(month_days: int, year_days: int) -> str:
    """Дней на счету нет — откуда они берутся."""
    return (f"{UNAVAILABLE}: на счету нет дней. Годовая подписка даёт {n_days(year_days)} за период, ежемесячная — по "
            f"{month_days} {plural_ru(month_days, 'день', 'дня', 'дней')} за каждое своевременное продление")


def emergency_code(address: str, code: str) -> str:
    """Куда и с каким кодом писать, если бот недоступен."""
    return (f"🆘 Если потеряешь доступ к боту — отправь письмо на <code>{_e(address)}</code> с темой "
            f"<code>{_e(code)}</code>: пауза снимется сама. Код одноразовый. Сохрани адрес и код в заметках")


__all__ = ["CODE_FAILED", "EXPIRED", "NO_DAYS", "NO_DAYS_YEAR", "TELEGRAM_RISK", "UNAVAILABLE", "ask", "bad_days",
           "emergency_code", "no_days", "other", "paused_note", "paused_toast", "preset"]
