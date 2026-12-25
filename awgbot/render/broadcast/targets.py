"""targets.py — слова экрана «📢 Объявление»: кто получит, тумблер продления, строки профилей с отметкой и сроком подписки."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Final

from awgbot.render.clock import Clock
from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

NAME: Final = "Объявление"
ALL: Final = "Все"
NEXT: Final = "➡️ Продолжить"
EXT: Final = "⏱ Продлить подписку"
TURN_ON: Final = "включить"
TURN_OFF: Final = "выключить"
PENDING: Final = "⏳ ждёт активации"
ABOUT: Final = "Получат владельцы и те, с кем они делятся устройствами"
ABOUT_EXT: Final = ("Получат только владельцы. Подписка продлится от своего конца, истекшая 🔴 — с сегодняшнего дня, "
                    "бессрочная ∞ не изменится")
NO_PROFILES: Final = "Профилей пока нет — объявлять некому"
NO_TARGETS: Final = "Никого не отметил — выбери хотя бы один профиль"
ALL_UNLIMITED: Final = ("Продлевать некого: у всех отмеченных подписка бессрочная. Выключи продление — уйдёт обычное "
                        "объявление")


def check(on: bool) -> str:
    return "✅" if on else "☑️"


def entry(on: bool, name: str) -> str:
    """Подпись слова-кнопки профиля."""
    return f"{check(on)} {name}"


def ends(clock: Clock, sub: Any) -> str:
    """Срок подписки в строке профиля — от него продление и пойдёт."""
    if sub is None or sub.end_shown is None:
        return "∞ не продлится"
    if sub.status == "expired":
        return f"🔴 истекла {clock.tg_d(sub.end_shown)}"
    return f"до {clock.tg_d(sub.end_shown)}"


def following(selected: int) -> str:
    return f"{NEXT} · {selected}" if selected else NEXT


def page(steps: Sequence[Step], ext: bool, verb: str, rows: Iterable[tuple[str, str]], turns: str, actions: str,
         at: tuple[int, int]) -> str:
    """`verb` — слово-кнопка тумблера, `rows` — строки страницы `at`, `actions` — ряды под ними."""
    return "".join([rich.path(*steps, page=page_label(*at)), rich.para(ABOUT_EXT if ext else ABOUT),
                    rich.facts([(EXT, f"{check(ext)} {'вкл' if ext else 'выкл'} · {verb}")]), rich.facts(rows), turns, actions])


__all__ = ["ALL", "ALL_UNLIMITED", "EXT", "NAME", "NEXT", "NO_PROFILES", "NO_TARGETS", "PENDING", "TURN_OFF", "TURN_ON",
           "check", "ends", "entry", "following", "page"]
