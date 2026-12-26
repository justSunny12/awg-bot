"""peers.py — слова «🔗 Связь подсетей»: адреса в туннеле всех шлюзов с VPN за шлюзом, строка — шлюз и его адреса;
связи нет — почему."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.gateways import terms
from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

TITLE: Final = "🔗 Связь подсетей"
OFF: Final = "Связи подсетей нет: у шлюзов нет адресов в туннеле — подробности на карточке шлюза"
FEW: Final = "Связь подсетей появится, когда VPN за шлюзом будет включён хотя бы у двух шлюзов"


def gateway(door: str) -> str:
    """Ячейка шлюза: значок и дверь в его карточку."""
    return f"🛰 {door}"


def twins(nets: Iterable[str]) -> str:
    return f"<code>{_e(', '.join(nets))}</code>"


def page(steps: Sequence[Step], rows: Iterable[tuple[str, str]], turns: str, *, count: int, at: tuple[int, int]) -> str:
    """Список шлюзов страницей; в пути — сколько шлюзов и страница."""
    return "".join([rich.path(*steps, Step(terms.step(TITLE)), tail=str(count), page=page_label(*at)), rich.table(rows),
                    turns])


def none(steps: Sequence[Step], why: str) -> str:
    """Связи нет — словами почему."""
    return rich.path(*steps, Step(terms.step(TITLE))) + rich.para(why)


__all__ = ["FEW", "OFF", "TITLE", "gateway", "none", "page", "twins"]
