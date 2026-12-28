"""traffic_of.py — слова трафика профиля за месяц: путь с именем и месяцем, дверь в карточку профиля и его итог,
таблица устройств со значком состояния. Расход снятых устройств — своей строкой: без неё устройства не сошлись бы с
итогом. Снятые шлюзы — следующей: в итог профиля они не идут, как и шлюзы в таблице."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.clock import Clock
from awgbot.render.lists import page_label
from awgbot.render.overview import month, terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step
from awgbot.render.units import Split, volume_split

REMOVED: Final = "🗑 Снятые устройства"
REMOVED_GATEWAYS: Final = "🗑 Снятые шлюзы"


def entry(icon: str, name: str) -> str:
    """Подпись двери устройства."""
    return f"{icon} {name}"


def page(steps: Sequence[Step], clock: Clock, who: str, rows: Sequence[month.Row], turns: str, *, used: int, rf: int,
         removed: int, removed_gateways: int, at: tuple[int, int], split: Split | None = None,
         rf_split: Split | None = None, removed_split: Split | None = None,
         removed_gateways_split: Split | None = None) -> str:
    """Экран; `who` — дверь в карточку профиля; `removed` — часть итога, оставшаяся от снятых устройств;
    `removed_gateways` — месяц снятых шлюзов, мимо итога; `split`, `rf_split`, `removed_split`,
    `removed_gateways_split` — разбивка итога, его части через шлюзы, части снятых и снятых шлюзов."""
    gone = [(label, volume_split(amount, parts)) for label, amount, parts in (
        (REMOVED, removed, removed_split), (REMOVED_GATEWAYS, removed_gateways, removed_gateways_split)) if amount]
    return "".join([rich.path(*steps, tail=month.label(clock), page=page_label(*at)),
                    rich.facts([(terms.PROFILE, who), *month.facts(used, rf, split, rf_split), *gone]), month.table(rows), turns,
                    "" if used or removed_gateways else rich.para(month.EMPTY)])


__all__ = ["REMOVED", "REMOVED_GATEWAYS", "entry", "page"]
