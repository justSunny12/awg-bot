"""tunnel.py — слова «🔀 Адреса в туннеле»: адреса своей сети в туннеле, какими их последним словом назвал шлюзу
сервер, — столбцом страницами; нет их или нет связи — словами."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

STEP: Final = "В туннеле"                # шаг пути «🔀 Адреса в туннеле»: полное имя с именем шлюза в строку не встаёт
EMPTY: Final = "Адресов в туннеле нет — сервер AWG их не прислал"


def page(steps: Sequence[Step], nets: Iterable[str], turns: str, *, count: int, at: tuple[int, int]) -> str:
    """Адреса страницей; в пути — сколько их, страница — под листанием: с ней путь не встаёт в строку."""
    shown = page_label(*at)
    return "".join([rich.path(*steps, Step(STEP), tail=str(count)), rich.table((f"<code>{_e(n)}</code>",) for n in nets),
                    turns, rich.foot(shown) if shown else ""])


def none(steps: Sequence[Step], why: str) -> str:
    return rich.path(*steps, Step(STEP)) + rich.para(why)


__all__ = ["EMPTY", "STEP", "none", "page"]
