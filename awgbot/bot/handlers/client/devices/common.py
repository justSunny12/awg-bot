"""common.py — помощники раздела устройств пользователя и гостя: виды реестра, таблицы отказов, выдача глазами роли,
чьё устройство глазами смотрящего, выходы экранов по роли и чтения устройства пачкой.

Гость — участник без своего профиля (`Who.profile`): он держит только переданное. Чьё устройство, бот берёт из самого
устройства, прочитанного от имени смотрящего: профиль устройства — свой, держатель есть — своё переданное; профиль
чужой — от друга (чужое агент смотрящему не отдал бы вовсе: «не найдено»).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

from aiogram.types import Message

from awgbot.agent.access.model import Who
from awgbot.agent.identity.model import Issued
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import GATEWAY, NO_DEVICE, Device, Parties
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.bot import errors, links, reads, show, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, FriendCB, Menu
from awgbot.bot.devices import issue, read
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.keyboards.invite import invite_kb
from awgbot.bot.middleware import CLIENT
from awgbot.proto.errors import RemoteError
from awgbot.render import issue as issue_words
from awgbot.render.devices import invite as invite_words
from awgbot.render.devices import terms
from awgbot.render.textfmt.atoms import Toast

# виды реестра экранов
CARD: Final = "dev"
LIST: Final = "devices"

GONE: Final = read.GONE                                         # устройства нет или оно не твоё
REFUSED: Final = {**read.GONE, GATEWAY: terms.GATEWAY_LOCKED}   # действия над устройством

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


def card_cb(who: Who, device: int) -> ui.Cb:
    """Карточка устройства у роли — «⬅️ Отмена» подтверждений."""
    return FriendCB(action="open", device_id=device) if guest(who) else DeviceCB(action="open", device_id=device)


def list_cb(who: Who) -> ui.Cb:
    """Список устройств у роли — «⬅️ Назад» карточки от друга."""
    return FriendCB(action="list") if guest(who) else Menu(action="devices")


def gen_row(who: Who, device: int) -> list[ui.Button]:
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


async def seen(link: Link, n: int) -> Seen:
    """Карточка одной пачкой; устройства нет или оно не твоё — отказ наружу (`read.gone`)."""
    devices = link.of(devices_api.Api, "devices")
    got = reads.batch_ok(await link.batch(
        devices.get.call(n), link.of(traffic_api.Api, "traffic").of_device.call(n),
        link.of(blocks_api.Api, "blocks").device.call(n), devices.parties.call(n)), NO_DEVICE)
    return Seen(got[0], got[1], got[2], got[3])


async def sides(link: Link, n: int, *more: Any) -> list[Any]:
    """Устройство и его стороны, следом — чтения `more` той же пачкой; отказ — наружу."""
    devices = link.of(devices_api.Api, "devices")
    return reads.batch_ok(await link.batch(devices.get.call(n), devices.parties.call(n), *more), NO_DEVICE)


def unsure(e: RemoteError) -> errors.Kind | None:
    """Вид отказа добавочного действия, после которого исход неизвестен (ответа нет в срок, служба перезапустилась,
    соединение закрылось, пока ждали ответа); исход известен — `None`. Правило то же, что у заведения устройства."""
    kind = errors.kind_of(e)
    if kind == "agent" and e.name == "unavailable" and e.data.get("why") == "closed":
        return "timeout"
    return kind if kind in ("timeout", "interrupted") else None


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
                                                               link_preview_options=show.NO_PREVIEW), live=False)
    await show.content_finisher(message, db, invite_words.sent(name), CLIENT, issue_kb.finisher())


__all__ = ["CARD", "GONE", "GUEST", "LIST", "OWN_BLOCK", "REFUSED", "Seen", "USER", "Whose", "card_cb", "gen_row", "guest",
           "invite", "list_cb", "seen", "sides", "unsure", "way", "whose"]
