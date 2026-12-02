"""Ряд сроков раздела — общий мастеру нового профиля и продлению: виды по два в ряд, подписи — `render/profiles/kinds`.

Какие виды показать, решает агент (`subscription.kinds` у мастера, `subscription.extend_kinds` у продления): ряд
лишь раскладывает переданное в порядке установки. «Бессрочно» в ряд не входит — его кнопку ставит только мастер."""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.bot import ui
from awgbot.bot.callbacks import PeriodCB
from awgbot.render.profiles import kinds as words

NEVER: Final = "never"


def terms(kinds: Sequence[tuple[str, str]], ctx: str, ref: int, *, keep: bool) -> list[list[tuple[str, PeriodCB]]]:
    """Сроки `kinds` — пары (вид, подпись установки) в порядке установки — рядами по два, без «бессрочно»."""
    return ui.grid([(words.label(k, label), PeriodCB(kind=k, ctx=ctx, ref=ref, keep=int(keep)))
                    for k, label in kinds if k != NEVER], 2)


__all__ = ["NEVER", "terms"]
