"""common.py — помощники обзорных экранов: таблица «профиля нет», имя бота для ссылок, страница текста."""
from __future__ import annotations

from typing import Any, Callable, Final, Sequence

from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import links, paging
from awgbot.bot.lists import page as pages
from awgbot.bot.place import Place
from awgbot.render.textfmt.atoms import Toast

GONE: Final = {NO_PROFILE: Toast.no_profile}       # экран профиля, которого нет: всплывашка, сообщение на месте
NONE: Final = pages.Page(text="", cur=0, total=1, start=0, stop=0)   # пустой список: листания нет


def bot_name(port: Any) -> str:
    """Имя своего бота для ссылок; порта нет — ссылки текстом."""
    return "" if port is None else links.bot_name(port)


def paged(rows: Sequence[str], place: Place | None, screen: str, ref: int, header: Callable[[str], str], sep: str,
          tail: str = "") -> pages.Page:
    """Страница экрана-списка на запомненном месте: записи — целиком, шапка — на каждой странице."""
    return pages.paged(list(rows), paging.page_of(place, screen, ref), header=header, sep=sep, gap="\n\n", tail=tail)


__all__ = ["GONE", "NONE", "bot_name", "paged"]
