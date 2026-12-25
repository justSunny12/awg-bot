"""memo.py — память черновика объявления: ключи в данных диалога, кандидаты в адресаты, замок чата и отложенный показ.

Черновик живёт в данных диалога (`bot/dialog.py`, вид `KIND`): между выбором и отправкой стоят сообщения человека, и
восстановить выбор из данных кнопки на том шаге неоткуда, а набор отмеченных в 64 байта не влезет. Имена отмеченных —
там же: черновик под каждым шагом рисуется без чтений.

Альбом Telegram доставляет несколькими обновлениями, по одному на картинку, и диспетчер разбирает их параллельно. Отсюда
двое: замок чата — иначе одновременные «прочитать и записать» черновика теряют картинки, — и пауза перед показом,
чтобы дождаться хвоста пачки и показать проверку один раз, а не по разу на картинку. Пауза покрывает только рассинхрон
доставки уже отправленного альбома: клиент шлёт его одним запросом, обновления приезжают пачкой сразу.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Iterable, Mapping, Sequence
from typing import Any, Final

from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import reads
from awgbot.bot.agent import Link
from awgbot.render.broadcast.announcement import Row

log = logging.getLogger(__name__)

KIND: Final = "bc"                     # вид диалога черновика
PICKED: Final = "picked"               # отмеченные профили
EXT: Final = "ext"                     # с продлением подписки
NAMES: Final = "names"                 # отмеченные, кто получит: (номер, имя) в порядке списка
DAYS: Final = "days"                   # на сколько дней продлеваем; 0 — не выбрано
TEXT: Final = "text"                   # текст с разметкой, как прислан
TEXT_LEN: Final = "text_len"           # видимых знаков текста: теги в счёт Telegram не идут
PHOTOS: Final = "photos"               # номера файлов картинок
DROPPED: Final = "dropped"             # картинок сверх альбома, не принятых с прошлой проверки
FRESH: Final = "fresh"                 # проверка на экране — нынешнего черновика; кусок, присланный после, это снимает
ALBUM: Final = "album"                 # альбом проверки в чате, пока он — нынешнего черновика: после рассылки остаётся следом
DAYS_MAX: Final = 365                  # своё число дней продления
SETTLE_S: Final = 1.5                  # пауза перед показом после картинки


def users(link: Link) -> Any:
    return link.of(users_api.Api, "users")


def subscription(link: Link) -> Any:
    return link.of(subscription_api.Api, "subscription")


def people(link: Link) -> Any:
    return link.of(people_api.Api, "people")


async def owners(link: Link) -> list[Profile]:
    """Кандидаты в адресаты — владельцы без профиля администратора (он сам отправитель) и без служебного (у него
    нет владельца), в порядке списка агента."""
    api = users(link)
    out: list[Profile] = []
    async for page in reads.pages(lambda after: api.list("name", after, reads.PAGE)):
        out += [p for p in page.items if p.kind == "owner" and not p.admin and not p.service]
    return out


def active(profiles: Sequence[Profile]) -> list[Profile]:
    """Предъявившие приглашение: остальным доставлять некуда."""
    return [p for p in profiles if p.state == "active"]


def picked(got: Mapping[str, Any]) -> list[int]:
    return [int(i) for i in got.get(PICKED) or ()]


def chosen(profiles: Sequence[Profile], ids: Sequence[int]) -> list[Row]:
    """Отмеченные, кто получит, — в порядке списка: не предъявивший приглашение нигде дальше не назван."""
    want = {int(i) for i in ids}
    return [(int(p.id), str(p.name)) for p in active(profiles) if int(p.id) in want]


def names(got: Mapping[str, Any]) -> list[Row]:
    return [(int(n), str(name)) for n, name in got.get(NAMES) or ()]


def reached(got: Mapping[str, Any], recipients: Iterable[Any]) -> list[Row]:
    """Из названных — чей владелец среди адресатов: профиль, удалённый после отметки, объявления не получит."""
    own = {int(p) for r in recipients for p in r.owns}
    return [row for row in names(got) if row[0] in own]


def ext(got: Mapping[str, Any]) -> bool:
    return bool(got.get(EXT))


def days(got: Mapping[str, Any]) -> int:
    """Дни продления; без продления или пока не выбраны — 0."""
    return int(got.get(DAYS) or 0) if ext(got) else 0


def text(got: Mapping[str, Any]) -> str:
    return str(got.get(TEXT) or "")


def photos(got: Mapping[str, Any]) -> list[str]:
    return [str(p) for p in got.get(PHOTOS) or ()]


# ── замок чата и отложенный показ ───────────────────────────────────────────
_locks: dict[tuple[int, int], asyncio.Lock] = {}       # (чат, цикл событий) → замок: замок привязан к циклу
_shows: dict[int, asyncio.Task[None]] = {}


def lock(chat: int) -> asyncio.Lock:
    key = (int(chat), id(asyncio.get_running_loop()))
    got = _locks.get(key)
    if got is None:
        got = _locks[key] = asyncio.Lock()
    return got


def cancel_show(chat: int) -> None:
    task = _shows.pop(int(chat), None)
    if task is not None:
        task.cancel()


def _done(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.error("проверка объявления не показана", exc_info=task.exception())


def show_later(chat: int, job: Coroutine[Any, Any, None]) -> None:
    """Показ после паузы. Отмена прежнего и запуск нового — вплотную, без ожидания между ними: в каком бы порядке ни
    кончились обновления одной пачки, живым остаётся один показ — последнего."""
    cancel_show(chat)
    task = asyncio.get_running_loop().create_task(job, name=f"bc-check-{chat}")
    task.add_done_callback(_done)
    _shows[int(chat)] = task


async def settle() -> None:
    """Дождаться хвоста пачки альбома."""
    await asyncio.sleep(SETTLE_S)


def started(chat: int) -> None:
    """Пауза кончилась, проверка собирается: отменять её больше нельзя — отмена между ответом Telegram и записью номеров
    оставила бы в чате альбом, которого никто не уберёт. Следующий показ дождётся замка и заменит этот."""
    if _shows.get(int(chat)) is asyncio.current_task():
        del _shows[int(chat)]


__all__ = ["ALBUM", "DAYS", "DAYS_MAX", "DROPPED", "EXT", "FRESH", "KIND", "NAMES", "PHOTOS", "PICKED", "SETTLE_S", "TEXT",
           "TEXT_LEN", "active", "cancel_show", "chosen", "days", "ext", "lock", "names", "owners", "people", "photos",
           "picked", "reached", "settle", "show_later", "started", "subscription", "text", "users"]
