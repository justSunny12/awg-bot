"""sites.py — слова экрана «📋 Свои сайты»: счётчик, таблица адресов, когда правка действует; итог удаления."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.lists import page_label
from awgbot.render.rfaccess.terms import short, site
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

HERE: Final = Step("Сайты")               # последний шаг пути: «Свои» сказано на экране
ABOUT: Final = "<b>Открываются с российского адреса</b>"
EMPTY: Final = ("Своих сайтов пока нет. Банки, госуслуги, маркетплейсы — уже в общем списке; добавляй те, что пишут "
                "«вы не из России»")
WHEN: Final = ("Правка действует в течение минуты; новый адрес — сразу или при первом запросе. Не сработало — переподключи "
               "VPN")
OWNER: Final = " (в чужом профиле — его владелец)"
MINE: Final = "свой"
REMOVE: Final = "убрать"


def page(steps: Sequence[Step], n: int, rows: Iterable[tuple[str, str]], turns: str, actions: str, at: tuple[int, int], *,
         admin: bool) -> str:
    """`rows` — (адрес, слово «убрать») страницы `at`."""
    top = rich.path(*steps, HERE, page=page_label(*at))
    if not n:
        return top + rich.para(EMPTY) + actions
    return "".join([top, rich.para(f"{ABOUT} · {n}"), rich.facts((site(d), f"{MINE} · {verb}") for d, verb in rows), turns,
                    actions, rich.quote(WHEN + (OWNER if admin else ""), more=True)])


def removed(domain: str) -> str:
    return f"{short(domain)}: убран"


__all__ = ["ABOUT", "EMPTY", "HERE", "REMOVE", "WHEN", "page", "removed"]
