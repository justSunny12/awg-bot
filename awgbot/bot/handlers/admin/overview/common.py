"""common.py — помощники обзорных экранов: таблица «профиля нет», профили по номерам из списка агента, имя бота
для ссылок, страница текста.

Профили по номерам читаются страницами `users.list` (порядок — по имени), пока не нашлись все: отдельного
чтения «профили по набору номеров» у агента нет. Профиль, пропавший между чтениями, просто не находится —
вызывающий решает, что делать со строкой.
"""
from __future__ import annotations

from typing import Any, Callable, Final, Sequence

from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import links, paging, reads
from awgbot.bot.agent import Link
from awgbot.bot.lists import page as pages
from awgbot.bot.place import Place
from awgbot.render.textfmt.atoms import Toast

GONE: Final = {NO_PROFILE: Toast.no_profile}       # экран профиля, которого нет: всплывашка, сообщение на месте
NONE: Final = pages.Page(text="", cur=0, total=1, start=0, stop=0)   # пустой список: листания нет


async def profiles(link: Link, wanted: set[int]) -> dict[int, Profile]:
    """Профили набора по номеру в порядке списка агента (по имени); не нашедшихся нет в ответе."""
    found: dict[int, Profile] = {}
    if not wanted:
        return found
    users = link.of(users_api.Api, "users")
    async for page in reads.pages(lambda after: users.list("name", after, reads.PAGE)):
        found.update({int(p.id): p for p in page.items if int(p.id) in wanted})
        if len(found) == len(wanted):
            break
    return found


def bot_name(port: Any) -> str:
    """Имя своего бота для ссылок; порта нет — ссылки текстом."""
    return "" if port is None else links.bot_name(port)


def paged(rows: Sequence[str], place: Place | None, screen: str, ref: int, header: Callable[[str], str], sep: str,
          tail: str = "") -> pages.Page:
    """Страница экрана-списка на запомненном месте: записи — целиком, шапка — на каждой странице."""
    return pages.paged(list(rows), paging.page_of(place, screen, ref), header=header, sep=sep, gap="\n\n", tail=tail)


__all__ = ["GONE", "NONE", "bot_name", "paged", "profiles"]
