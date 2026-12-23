"""common.py — помощники раздела «Объявление»: ключи черновика в данных диалога, кандидаты в адресаты, замок чата и
отложенное превью.

Черновик живёт в данных диалога (`bot/dialog.py`, вид `KIND`): между выбором и подтверждением стоят сообщения
человека, и восстановить выбор из данных кнопки на том шаге неоткуда, а набор отмеченных в 64 байта не влезет.

Альбом Telegram доставляет несколькими обновлениями, по одному на картинку, и диспетчер разбирает их параллельно. Отсюда
двое: замок чата — иначе одновременные «прочитать и записать» черновика теряют картинки, — и пауза перед превью,
чтобы дождаться хвоста пачки и собрать превью один раз, а не по разу на картинку. Пауза покрывает только рассинхрон
доставки уже отправленного альбома: клиент шлёт его одним запросом, обновления приезжают пачкой сразу.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Sequence
from typing import Any, Final, Mapping

from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.place import Place
from awgbot.render.broadcast.announcement import Row

log = logging.getLogger(__name__)

KIND: Final = "bc"                     # вид диалога черновика
PICKED: Final = "picked"               # отмеченные профили
EXT: Final = "ext"                     # с продлением подписки
DAYS: Final = "days"                   # на сколько дней продлеваем
TEXT: Final = "text"                   # текст с разметкой, как прислан
TEXT_LEN: Final = "text_len"           # видимых знаков текста: теги в счёт Telegram не идут
PHOTOS: Final = "photos"               # номера файлов картинок
DROPPED: Final = "dropped"             # картинок сверх альбома, не принятых с прошлого превью
SHOWN: Final = "shown"                 # превью на экране (альбом, блок или отказ): следующее превью удаляет его
FRESH: Final = "fresh"                 # превью на экране — нынешнего черновика; кусок, присланный после, его снимает
ALBUM: Final = "album"                 # альбом-превью: после рассылки он остаётся следом
DAYS_MAX: Final = 365                  # своё число дней продления
SETTLE_S: Final = 1.5                  # пауза перед превью после картинки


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


def chosen(profiles: Sequence[Profile], picked: Sequence[int]) -> list[Profile]:
    """Отмеченные, кто получит, — в порядке списка: не предъявивший приглашение в превью и отчёте не назван."""
    want = {int(i) for i in picked}
    return [p for p in active(profiles) if int(p.id) in want]


def rows(profiles: Sequence[Profile]) -> list[Row]:
    return [(int(p.id), str(p.name)) for p in profiles]


def picked(data: Mapping[str, Any]) -> list[int]:
    return [int(i) for i in data.get(PICKED) or ()]


async def main(data: Mapping[str, Any], place: Place, **extra: Any) -> screens.Parts | None:
    """Главная роли — выход из объявления."""
    return await screens.render("main", 0, data, place=place, **extra)


# ── замок чата и отложенное превью ──────────────────────────────────────────
_locks: dict[tuple[int, int], asyncio.Lock] = {}       # (чат, цикл событий) → замок: замок привязан к циклу
_renders: dict[int, asyncio.Task[None]] = {}


def lock(chat: int) -> asyncio.Lock:
    key = (int(chat), id(asyncio.get_running_loop()))
    got = _locks.get(key)
    if got is None:
        got = _locks[key] = asyncio.Lock()
    return got


def cancel_render(chat: int) -> None:
    task = _renders.pop(int(chat), None)
    if task is not None:
        task.cancel()


def _done(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.error("превью объявления не собралось", exc_info=task.exception())


def render_later(chat: int, job: Coroutine[Any, Any, None]) -> None:
    """Превью после паузы. Отмена прежнего и запуск нового — вплотную, без ожидания между ними: в каком бы порядке ни
    кончились обновления одной пачки, живым остаётся одно превью — последнего."""
    cancel_render(chat)
    task = asyncio.get_running_loop().create_task(job, name=f"bc-preview-{chat}")
    task.add_done_callback(_done)
    _renders[int(chat)] = task


async def settle() -> None:
    """Дождаться хвоста пачки альбома."""
    await asyncio.sleep(SETTLE_S)


def started(chat: int) -> None:
    """Пауза кончилась, превью собирается: отменять его больше нельзя — отмена между ответом Telegram и записью номеров
    оставила бы в чате альбом, которого никто не уберёт. Следующее превью дождётся замка и заменит это."""
    if _renders.get(int(chat)) is asyncio.current_task():
        del _renders[int(chat)]


__all__ = ["ALBUM", "DAYS", "DAYS_MAX", "DROPPED", "EXT", "FRESH", "KIND", "PHOTOS", "PICKED", "SETTLE_S", "SHOWN", "TEXT",
           "TEXT_LEN", "active", "cancel_render", "chosen", "lock", "main", "owners", "people", "picked",
           "render_later", "rows", "settle", "started", "subscription", "users"]
