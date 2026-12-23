"""add.py — заведение устройства, одно на раздел устройств трёх ролей и на гайд: имя из ввода, действие, отказ словами.

Заведение — добавочное действие: повтор заводит второе устройство, а агент дубль имени не отвергает. Поэтому «ответа нет
в срок» и «служба перезапустилась» — не повод открыть диалог заново: `refusal` отвечает на них словами каркаса, и раздел
показывает экран-цель, прочитанный заново, — устройство в списке видно. Прочее (нет прав, агент не отвечает, занят)
`refusal` поднимает дальше: не исполнено наверняка, слова говорит вход.
"""
from __future__ import annotations

from typing import Final

from aiogram.types import Message

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import ADDRESS_BUSY, NO_SEAT, POOL_FULL, Device, Seat
from awgbot.agent.people import api as people_api
from awgbot.bot import errors, show
from awgbot.bot.agent import Link
from awgbot.bot.inputs import DEVICE_NAME_MAX
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render import chat as chat_words
from awgbot.render.devices import add as words
from awgbot.render.textfmt.atoms import fail

REFUSED: Final = {POOL_FULL: words.POOL_FULL, ADDRESS_BUSY: words.ADDRESS_BUSY}


async def name(message: Message, db: Db) -> str | None:
    """Имя устройства из ввода человека; пустое или длиннее договора — переспрос отдельным сообщением и `None`. Ввод
    в обоих случаях служебный: уходит уборкой."""
    said = (message.text or "").strip()
    await show.keep_input(db, message)
    if not said:
        await show.ask_tracked(message, db, chat_words.NAME_EMPTY)
        return None
    if len(said) > DEVICE_NAME_MAX:
        await show.ask_tracked(message, db, chat_words.name_long(DEVICE_NAME_MAX))
        return None
    return said


async def seats(link: Link, profile: int) -> Seat:
    got: Seat = await link.of(devices_api.Api, "devices").seats(profile)
    return got


async def add(link: Link, profile: int, called: str, limit: int | None = None) -> Device:
    """Завести устройство; `limit` — предел трафика в байтах одной операцией с заведением (0 — без своего предела)."""
    got: Device
    if limit is None:
        got = await link.of(devices_api.Api, "devices").add(profile, called)
    else:
        got = await link.of(people_api.Api, "people").device_limited(profile, called, Bytes(limit))
    return got


async def refusal(link: Link, profile: int, e: RemoteError) -> str:
    """Отказ заведения строкой итога «⚠️ …»; не отсюда — наружу. Мест нет — сколько удалить, по счёту сейчас: место за
    время ввода мог занять и другой экран."""
    code = errors.why(e)
    if code == NO_SEAT:
        seat = await seats(link, profile)
        return fail(words.full(int(seat.used), int(seat.limit)))
    if code in REFUSED:
        return fail(REFUSED[code])
    kind = errors.kind_of(e)
    if kind not in ("timeout", "interrupted"):
        raise e
    errors.note(e, kind)
    return errors.line(kind)


__all__ = ["REFUSED", "add", "name", "refusal", "seats"]
