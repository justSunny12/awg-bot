"""common.py — помощники раздела устройств пользователя и гостя: виды реестра, таблицы отказов, выдача глазами роли,
чьё устройство глазами смотрящего, выходы экранов по роли и чтения устройства пачкой.

Гость — участник без своего профиля (`Who.profile`): он держит только переданное. Чьё устройство, бот берёт из самого
устройства, прочитанного от имени смотрящего: профиль устройства — свой, держатель есть — своё переданное; профиль
чужой — от друга (чужое агент смотрящему не отдал бы вовсе: «не найдено»).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

from aiogram.types import InlineKeyboardMarkup, Message

from awgbot.agent.access.model import Who
from awgbot.agent.identity.model import Issued
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import BLOCKED, GATEWAY, NO_DEVICE, WITHHELD, Device, Parties
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Switch
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import OVER_PROFILE, DeviceUsage
from awgbot.bot import errors, links, reads, show, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import CancelCB, DeviceCB, FriendCB, Menu
from awgbot.bot.devices import issue, read
from awgbot.bot.keyboards import bar
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.keyboards.invite import invite_kb
from awgbot.bot.middleware import CLIENT, INVITED
from awgbot.proto.errors import RemoteError
from awgbot.render import issue as issue_words
from awgbot.render.devices import creation
from awgbot.render.devices import invite as invite_words
from awgbot.render.devices import terms
from awgbot.render.textfmt.atoms import Toast, fail
from awgbot.render.textfmt.fit import Step

# виды реестра экранов
CARD: Final = "dev"
LIST: Final = "devices"

GONE: Final = read.GONE                                         # устройства нет или оно не твоё
REFUSED: Final = {**read.GONE, GATEWAY: terms.GATEWAY_LOCKED}   # действия над устройством
UNSENT: Final = {**REFUSED, BLOCKED: terms.UNSENT_BLOCKED, WITHHELD: terms.UNSENT}     # передача и её код

_GUEST_MENU: Final = FriendCB(action="refresh")
USER: Final = issue.Way(button=lambda action, device: DeviceCB(action=action, device_id=device),
                        menu=Menu(action="main"), nothing=Toast.add_device_first, finisher=issue_kb.finisher())
GUEST: Final = issue.Way(button=lambda action, device: FriendCB(action=action, device_id=device), menu=_GUEST_MENU,
                         nothing=terms.NOTHING_HELD, finisher=ui.rows(ui.to_menu(_GUEST_MENU)))
_LABELS: Final = (issue_words.LINK, issue_words.QR, issue_words.FILE)

Whose = Literal["own", "lent", "held"]
OWN_BLOCK: Final = "user"                                       # своя блокировка — ручная причина владельца или держателя


def guest(who: Who) -> bool:
    return who.profile is None


def way(who: Who) -> issue.Way:
    return GUEST if guest(who) else USER


def cancel(device: int) -> CancelCB:
    """«Отмена» слоя над карточкой: она же без слоя, диалог закрыт."""
    return CancelCB(kind=CARD, ref=device)


def steps(who: Who) -> tuple[Step, ...]:
    """Путь до списка устройств у роли."""
    return bar.steps(INVITED if guest(who) else CLIENT, "devices")


def under(who: Who, *, at_root: bool) -> InlineKeyboardMarkup:
    """Панель под экранами раздела; `at_root` — под самим списком."""
    got = bar.bar(INVITED if guest(who) else CLIENT, "devices", gateways=False, at_root=at_root)
    assert got is not None
    return got


def gen_row(who: Who, device: int) -> list[tuple[str, ui.Cb]]:
    """Ряд выдачи одного устройства данными кнопок роли."""
    button = way(who).button
    return [(label, button(action, device)) for action, label in zip(issue_kb.ACTIONS, _LABELS)]


def whose(who: Who, d: Device, parties: Parties | None = None) -> Whose:
    """Своё, своё переданное (держатель — по сторонам, если прочитаны: устройство вернули между чтениями) или от
    друга."""
    if who.profile is None or int(d.profile) != int(who.profile):
        return "held"
    holder = d.holder if parties is None else parties.holder
    return "own" if holder is None else "lent"


@dataclass(frozen=True)
class Seen:
    """Устройство и всё, что о нём говорит карточка."""
    device: Device
    usage: DeviceUsage
    closure: Closure
    parties: Parties
    switch: Switch | None           # доступ через шлюзы; `None` — устройство от друга: им распоряжается не здесь
    whose: Whose
    more: list[Any]                 # чтения вызывающего


async def seen(link: Link, who: Who, n: int, *more: Any) -> Seen:
    """Карточка и чтения `more` её слоя одной пачкой; устройства нет или оно не твоё — отказ наружу (`read.gone`)."""
    devices = link.of(devices_api.Api, "devices")
    calls = [devices.get.call(n), link.of(traffic_api.Api, "traffic").of_device.call(n),
             link.of(blocks_api.Api, "blocks").device.call(n), devices.parties.call(n), *more]
    mine = not guest(who) and all(int(h.device) != n for h in who.held)
    if mine:
        calls.append(link.of(routing_api.Api, "routing").device.call(n))
    got = reads.batch_ok(await link.batch(*calls), NO_DEVICE)
    return Seen(got[0], got[1], got[2], got[3], got[-1] if mine else None, whose(who, got[0], got[3]),
                got[4:4 + len(more)])


def cap(e: RemoteError) -> int | None:
    """Предел профиля из отказа `over_profile` — нынешний; иной отказ — `None`."""
    return int(str(e.data["limit"])) if errors.why(e) == OVER_PROFILE else None


def over(e: RemoteError) -> str | None:
    """«⚠️ Не больше … — лимита профиля» по отказу `over_profile`; иной отказ — `None`."""
    limit = cap(e)
    return None if limit is None else fail(creation.over(limit))


async def invite(message: Message, db: Any, port: Any, name: str, issued: Issued) -> None:
    """Приглашение другу на устройство `name` и завершитель под ним — в чат `message`. Оба — выданное содержимое:
    уходят уборкой при возврате в меню; живое меню — завершитель, у приглашения кнопки пересылки остаются."""
    bot = message.bot
    called = links.bot_name(port) or (str((await bot.me()).username or "") if bot is not None else "")
    if not called:
        raise RuntimeError("bot without a username: the invite link cannot be built")
    code = str(issued.code)
    url = f"https://t.me/{called}?start={code}"
    text = invite_words.invite(name, url, called, code)
    markup = invite_kb(invite_words.plain(name, url, called, code), url)
    await show.content_out(message, db, lambda: message.answer(text, reply_markup=markup,
                                                               link_preview_options=show.NO_PREVIEW), live=False, issued=True)
    await show.content_finisher(message, db, invite_words.sent(name), CLIENT, issue_kb.finisher())


__all__ = ["CARD", "GONE", "GUEST", "LIST", "OWN_BLOCK", "REFUSED", "Seen", "UNSENT", "USER", "Whose", "cancel", "cap",
           "gen_row", "guest", "invite", "over", "seen", "steps", "under", "way", "whose"]
