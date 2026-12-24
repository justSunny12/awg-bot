"""extend.py — слова продления подписки профиля администратором: экран с точкой отсчёта и долгом отсрочки,
всплывашки, итог продления; подписи тумблера остатка (подписи сроков — `kinds`).

Точка отсчёта меняется вместе с тумблером остатка: с остатком — от конца периода, без него и у истёкшей — от
«сейчас». Остаток — по готовым секундам агента (`Sub.left_s`), долг отсрочки — целыми днями. Бессрочную не
продлевают — срок задаётся в «✏️ Изменить».
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.profiles import kinds, terms
from awgbot.render.screen import head
from awgbot.render.timeutil import left_brief

KEEP_ON: Final = "✅ Остаток: сохранить"
KEEP_OFF: Final = "☑️ Остаток: сжечь"
_CREDITED: Final = frozenset({"year", "month"})      # счёт приостановки бывает только у них
_NOT_CREDITED: Final = frozenset({"expired", "grace", "cap"})

EXTEND_FOREVER_TOAST: Final = f"Подписка бессрочная — срок задаётся в «{terms.EDIT}»"


def extend_text(clock: Clock, who: str, *, end: Moment | None, expired: bool, left_s: int, debt_days: int,
                keep: bool) -> str:
    """«⏱ Продление: [Ксюша]» и точка отсчёта; долг отсрочки — предупреждением."""
    top = head("⏱ Продление", value=who)
    if end is None:
        return top + f"\nПодписка бессрочная — срок задаётся в «{terms.EDIT}» → «{terms.EDIT_PERIOD}»"
    if expired:
        now = f"Продлю от сегодня — подписка истекла {clock.date(end)}"
    elif keep:
        now = f"Продлю от {clock.end(end)} — остаток {left_brief(left_s)} сохранится"
    else:
        now = f"Продлю от сегодня — остаток {left_brief(left_s)} сгорит"
    lines = [top, now]
    if debt_days > 0:
        lines.append(f"⚠️ Брал отсрочку на {debt_days} дн. — она вычтется из продления, поэтому сроки короче "
                     "отсрочки недоступны")
    return "\n".join(lines)


def extended_toast(clock: Clock, name: str, kind: str, end: Moment | None, *, credit_kind: str, reason: str,
                   before: int, after: int) -> str:
    """Всплывашка итога продления, простой текст: «Ксюша: подписка продлена на месяц, до 12.11 18:00 · дней паузы
    +2 → 6»; счёт паузы не пополнился — «дни паузы не начислены, доступно N». Начисленное больше нигде не видно —
    поэтому оно здесь целиком."""
    if end is None:
        return f"{name}: подписка теперь бессрочная"
    tail = f"до {clock.end(end)}"
    if credit_kind in _CREDITED:
        if reason in _NOT_CREDITED:
            tail += f" · дни паузы не начислены, доступно {after}"
        else:
            tail += f" · дней паузы +{after - before} → {after}"
    return f"{name}: подписка продлена на {kinds.accusative(kind)}, {tail}"


__all__ = ["EXTEND_FOREVER_TOAST", "KEEP_OFF", "KEEP_ON", "extend_text", "extended_toast"]
