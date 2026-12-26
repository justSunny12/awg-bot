"""reads.py — чтения агента, общие для разделов бота: обход страниц списка курсором, ответы пачки чтений, все
устройства профиля, привязка Telegram участника и сам он — человеком на экране, трафик частями ↑ и ↓.

Общие по природе, а не по первому разделу: страница списка — тип провода (`proto.types.Page`), привязка — поле
договора участника; их берут и главная пользователя, и разделы администратора.

Пачка чтений. Отказ любого чтения — отказ всей пачки, и код пропавшего объекта экрана (`first`: «профиля нет» у
профилей, «устройства нет» у устройств) — прежде прочих: объект пропал между чтениями, и остальные отказы пачки — его
следствие. Одно правило у всех экранов, иначе один и тот же пропавший объект на одном экране — всплывашка, а на
соседнем — внутренняя ошибка.
"""
from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Awaitable, Callable, Final, Sequence, TypeVar

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Party
from awgbot.agent.traffic.model import Flow
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot.agent import VIA, Link
from awgbot.bot.errors import why
from awgbot.proto.client import Call, options
from awgbot.proto.errors import RemoteError
from awgbot.proto.frame import MAX_BATCH
from awgbot.proto.types import Page
from awgbot.render.person import Person
from awgbot.render.units import Split

TELEGRAM: Final = "telegram"          # поставщик привязки Telegram в договоре участника
PAGE: Final = 200                     # страница списков агента (`users.list`, `devices.list`): наибольшая по договору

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


def batch_ok(got: Sequence[Any], first: str) -> list[Any]:
    """Ответы пачки чтений как есть; отказ — наружу, отказ с кодом `first` прежде прочих."""
    failed = [one for one in got if isinstance(one, RemoteError)]
    if failed:
        raise next((e for e in failed if why(e) == first), failed[0])
    return list(got)


async def batched(link: Link, calls: Sequence[Call]) -> list[Any]:
    """Пачка чтений любой длины: провод берёт не больше `MAX_BATCH` вызовов разом. Отказы — на своих местах, как у
    `link.batch`."""
    return [one for at in range(0, len(calls), MAX_BATCH) for one in await link.batch(*calls[at:at + MAX_BATCH])]


async def tried(call: Awaitable[T], limit: float | None = None) -> T | RemoteError:
    """Чтение рядом с пачкой: долгому (ходит к службе хоста) в пачке не место. Отказ — на своём месте, как в пачке;
    `limit` — сколько ждать, секунд: не дождались — отказ «ответа нет в срок»."""
    try:
        if limit is None:
            return await call
        # срок — и самому вызову: иначе по сроку кончилось бы только ожидание, а нить бота и место у агента чтение
        # держало бы до конца класса операции — минуты, и несколько нажатий заняли бы всю очередь людей
        with options(dl=int(limit * 1000)):
            return await asyncio.wait_for(call, limit)
    except RemoteError as e:
        return e
    except TimeoutError:
        return RemoteError("timeout", {}, via=VIA)     # агент не ответил в срок: вид отказа — его, а не «внутренняя»


async def devices_all(link: Link, n: int, first: Page[Device] | None = None) -> list[Device]:
    """Все устройства владельца `n`; `first` — первая страница, если она уже пришла пачкой."""
    devices = link.of(devices_api.Api, "devices")
    out: list[Device] = []
    async for page in pages(lambda after: devices.list(n, after, PAGE), first):
        out += page.items
    return out


async def profiles(link: Link, wanted: set[int], first: Page[Profile] | None = None) -> dict[int, Profile]:
    """Профили по номерам — страницами `users.list` в его порядке (по имени), пока не нашлись все: чтения «профили по
    набору номеров» у агента нет. Не нашедшихся (пропали между чтениями) в ответе нет; `first` — первая страница, если
    она уже пришла пачкой."""
    found: dict[int, Profile] = {}
    if not wanted:
        return found
    users = link.of(users_api.Api, "users")
    async for page in pages(lambda after: users.list("name", after, PAGE), first):
        found.update({int(p.id): p for p in page.items if int(p.id) in wanted})
        if len(found) == len(wanted):
            break
    return found


def telegram_of(bindings: Sequence[Any]) -> Any | None:
    """Привязка Telegram среди привязок участника — первая; нет её — `None`."""
    return next((b for b in bindings if b.provider == TELEGRAM), None)


def person(party: Party) -> Person:
    """Сторона передачи для ссылки на человека: подпись его аккаунта Telegram, иначе имя профиля."""
    chat = telegram_of(party.bindings)
    if chat is None:
        return Person(party.name, "", "")
    return Person(chat.label or party.name, chat.subject, chat.handle)


def updown(f: Flow, arrows: bool) -> Split | None:
    """Трафик частями для показа, если смотрящий их просил (`arrows` данных обновления): ↑ — от устройства, ↓ — к нему."""
    return (int(f.rx), int(f.tx)) if arrows else None


__all__ = ["PAGE", "TELEGRAM", "batch_ok", "batched", "devices_all", "pages", "person", "profiles", "telegram_of", "tried",
           "updown"]
