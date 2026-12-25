"""common.py — помощники раздела подписки: договор агента, свой профиль, чтения экрана пачкой, таблица «профиля нет»,
«Отмена» слоя, отказ с возвратом на экран подписки."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Subject
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Rules, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.store import Db
from awgbot.render.textfmt.atoms import Toast, toast_cap

CARD: Final = "sub"                                # вид экрана подписки в реестре
GONE: Final = {NO_PROFILE: Toast.no_profile}       # профиля нет — нажатию всплывашка
CANCEL: Final = CancelCB(kind=CARD)                # «Отмена» слоя: экран без него, диалог закрыт


def api(link: Link) -> Any:
    return link.of(subscription_api.Api, "subscription")


def own(who: Who) -> int:
    """Свой профиль: слово маршрута `client` — только у участника с ним."""
    assert who.profile is not None
    return int(who.profile)


@dataclass(frozen=True)
class Seen:
    """Подписка и всё, что говорит её экран."""
    sub: Sub
    rules: Rules
    usage: Usage
    seat: Seat
    closure: Closure
    subject: Subject
    more: list[Any]                 # чтения вызывающего


async def seen(link: Link, profile: int, *more: Any) -> Seen:
    """Экран и чтения `more` его слоя одной пачкой; профиля нет — отказ `no_profile` наружу."""
    sub = api(link)
    got = reads.batch_ok(await link.batch(
        sub.get.call(profile), sub.rules.call(), link.of(traffic_api.Api, "traffic").month.call(profile),
        link.of(devices_api.Api, "devices").seats.call(profile),
        link.of(blocks_api.Api, "blocks").profile.call(profile),
        link.of(routing_api.Api, "routing").subject.call(profile), *more), NO_PROFILE)
    return Seen(got[0], got[1], got[2], got[3], got[4], got[5], got[6:])


async def back_to_card(cb: CallbackQuery, db: Db, said: str, data: dict[str, Any], **ctx: Any) -> None:
    """Действие не вышло, экран под кнопкой устарел: отказ окном и экран подписки на его месте; не собрался —
    остаётся один отказ."""
    await cb.answer(toast_cap(said), show_alert=True)
    shown = await screens.render(CARD, 0, data, place=show.origin(cb)[1], db=db, **ctx)
    if shown is not None:
        await show.edit(cb, db, *shown)


__all__ = ["CANCEL", "CARD", "GONE", "Seen", "api", "back_to_card", "own", "seen"]
