"""reads.py — чтения агента, общие для разделов бота: обход страниц списка курсором и привязка Telegram участника.

Общие по природе, а не по первому разделу: страница списка — тип провода (`proto.types.Page`), привязка — поле
договора участника; их берут и главная пользователя, и разделы администратора.
"""
from __future__ import annotations

from typing import Any, AsyncIterator, Awaitable, Callable, Final, Sequence, TypeVar

from awgbot.proto.types import Page

TELEGRAM: Final = "telegram"          # поставщик привязки Telegram в договоре участника

T = TypeVar("T")


async def pages(fetch: Callable[[int], Awaitable[Page[T]]], first: Page[T] | None = None) -> AsyncIterator[Page[T]]:
    """Страницы списка агента по очереди, курсором ответа: `fetch(after)` читает страницу с курсора, `first` —
    первая, если она уже пришла пачкой. Следующая читается, только когда её просят: вызывающий, который нашёл всё
    нужное, выходит раньше и лишних чтений не делает."""
    page = first if first is not None else await fetch(0)
    while True:
        yield page
        if page.next is None:
            return
        page = await fetch(int(page.next))


def telegram_of(bindings: Sequence[Any]) -> Any | None:
    """Привязка Telegram среди привязок участника — первая; нет её — `None`."""
    return next((b for b in bindings if b.provider == TELEGRAM), None)


__all__ = ["TELEGRAM", "pages", "telegram_of"]
