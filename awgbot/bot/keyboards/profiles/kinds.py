"""Кнопки сроков раздела — общие мастеру нового профиля и продлению; подписи — `render/profiles/kinds`.

Какие виды показать, решает агент (`subscription.kinds` у мастера, `subscription.extend_kinds` у продления): здесь лишь
кнопки переданного в порядке установки. «Бессрочно» среди них нет — его кнопку ставит только мастер."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.bot.callbacks import PeriodCB
from awgbot.render.profiles import kinds as words

NEVER: Final = "never"


def terms(kinds: Sequence[tuple[str, str]], ctx: str, ref: int, *, keep: bool) -> list[tuple[str, PeriodCB]]:
    """Сроки `kinds` — пары (вид, подпись установки) в порядке установки."""
    return [(words.label(k, label), PeriodCB(kind=k, ctx=ctx, ref=ref, keep=int(keep))) for k, label in kinds if k != NEVER]


__all__ = ["NEVER", "terms"]
