"""extend.py — слова продления подписки профиля администратором, слоем: точка отсчёта и долг отсрочки, бессрочная,
всплывашка итога; подписи тумблера остатка (подписи сроков — `kinds`).

Точка отсчёта меняется вместе с тумблером остатка: с остатком — от конца периода, без него и у истёкшей — от
«сейчас». Остаток — по готовым секундам агента (`Sub.left_s`), долг отсрочки — целыми днями. Бессрочную не
продлевают — срок задаётся в строке «Период» карточки.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.profiles import kinds, terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.timeutil import left_brief

KEEP_ON: Final = "✅ Остаток: сохранить"
KEEP_OFF: Final = "☑️ Остаток: сжечь"
_CREDITED: Final = frozenset({"year", "month"})      # счёт приостановки бывает только у них
_NOT_CREDITED: Final = frozenset({"expired", "grace", "cap"})

TO_PERIOD: Final = f"✏️ {terms.PERIOD}"
EXTEND_FOREVER_TOAST: Final = f"Подписка бессрочная — срок задаётся в строке «{terms.PERIOD}» карточки"


def _head(name: str) -> str:
    return f"⏱ <b>Продление:</b> {_e(name)}"


def forever(name: str) -> str:
    """Бессрочную не продлевают."""
    return rich.para(_head(name), EXTEND_FOREVER_TOAST)


def ask(clock: Clock, name: str, *, end: Moment, expired: bool, left_s: int, debt_days: int, keep: bool) -> str:
    """«⏱ Продление: Ксюша» и точка отсчёта; долг отсрочки — предупреждением."""
    if expired:
        now = f"Продлю от сегодня — подписка истекла {clock.date(end)}"
    elif keep:
        now = f"Продлю от {clock.end_bare(end)} — остаток {left_brief(left_s)} сохранится"
    else:
        now = f"Продлю от сегодня — остаток {left_brief(left_s)} сгорит"
    debt = [f"⚠️ Брал отсрочку на {debt_days} дн. — она вычтется из продления, поэтому сроки короче отсрочки недоступны"]
    return rich.para(_head(name), now, *(debt if debt_days > 0 else []))


def extended_toast(clock: Clock, name: str, kind: str, end: Moment | None, *, credit_kind: str, reason: str,
                   before: int, after: int) -> str:
    """Всплывашка итога продления, простой текст: «Ксюша: подписка продлена на месяц, до 12.11 18:00 · дней паузы
    +2 → 6»; счёт паузы не пополнился — «дни паузы не начислены, доступно N». Начисленное больше нигде не видно —
    поэтому оно здесь целиком."""
    if end is None:
        return f"{name}: подписка теперь бессрочная"
    tail = f"до {clock.end_bare(end)}"
    if credit_kind in _CREDITED:
        if reason in _NOT_CREDITED:
            tail += f" · дни паузы не начислены, доступно {after}"
        else:
            tail += f" · дней паузы +{after - before} → {after}"
    return f"{name}: подписка продлена на {kinds.accusative(kind)}, {tail}"


__all__ = ["EXTEND_FOREVER_TOAST", "KEEP_OFF", "KEEP_ON", "TO_PERIOD", "ask", "extended_toast", "forever"]
