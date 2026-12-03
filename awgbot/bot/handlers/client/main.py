"""main.py — главная пользователя: одна пачка чтений агента от его имени и склейка экрана.

Что считается решением о предмете, бот не повторяет: «виден ли доступ через шлюзы» — переключатели
`routing.subject` (разрешено ли владельцу), работает ли он — `Subject.state`; почему доступа нет и какие причины
пользователю не показывать — `blocks.Closure.reasons` (агент отдаёт то, что видит смотрящий; скрытую
приостановку администратора не отдаёт и `subscription.get`); истекла ли подписка и предупреждали ли о скором
конце — `subscription.get`. Бот считает только показ: счётчики, порядок строк, видимость кнопок.
"""
from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Held, Party, Seat
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Subject
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.bot import reads
from awgbot.bot.agent import Link
from awgbot.bot.keyboards import client as kb
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.panel import client as words


def party_owner(party: Party) -> words.Owner:
    """Владелец переданного устройства для ссылки на человека: подпись его аккаунта Telegram, иначе имя
    профиля (общее с главной держателя)."""
    chat = reads.telegram_of(party.bindings)
    if chat is None:
        return words.Owner(party.name, "", "")
    return words.Owner(chat.label or party.name, chat.subject, chat.handle)


def _owner(held: list[Held]) -> words.Owner | None:
    """Владелец первого чужого устройства в держании."""
    return party_owner(held[0].owner) if held else None


def rf_state(subject: Subject) -> words.Rf:
    """Доступ через шлюзы глазами субъекта (общее с главной держателя): пусто — не выдан ни на одном его
    устройстве."""
    if not any(s.allowed for s in subject.devices if not s.gateway):
        return ""
    if not subject.on:
        return "off"
    return "up" if subject.state == "up" else "down"


def _access(closure: Closure, sub: Sub) -> tuple[str, str | None]:
    """(строка «почему доступа нет», вид видимой паузы)."""
    pause = sub.pause.mode if sub.pause is not None else None
    if "traffic_profile" in closure.reasons:
        return words.TRAFFIC_EXHAUSTED, pause
    if pause is not None:
        return words.PAUSED, pause
    # причину ставит такт сроков; конец, прошедший до такта, — ещё не закрытый доступ
    if "expiry" in closure.reasons:
        return words.EXPIRED, pause
    return "", pause


async def render(*, who: Who, link: Link, clock: Clock, port: Any, **_: Any) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) главной пользователя."""
    profile = who.profile
    assert profile is not None                    # слово маршрута `client` — только у участника со своим профилем
    devices = link.of(devices_api.Api, "devices")
    calls = [devices.seats.call(profile), link.of(subscription_api.Api, "subscription").get.call(profile),
             link.of(blocks_api.Api, "blocks").profile.call(profile),
             link.of(traffic_api.Api, "traffic").month.call(profile),
             link.of(routing_api.Api, "routing").subject.call(profile),
             link.of(peers_api.Service, "peers").alive.call()]
    if who.holder is not None:
        calls.append(devices.held.call(who.holder))
    got = await link.batch(*calls)
    for one in got:
        if isinstance(one, RemoteError):
            raise one
    seat: Seat = got[0]
    sub: Sub = got[1]
    closure: Closure = got[2]
    usage: Usage = got[3]
    subject: Subject = got[4]
    alive: Alive = got[5]
    held: list[Held] = got[6] if who.holder is not None else []
    username = port.identity().username or ""
    access, pause = _access(closure, sub)
    rf = rf_state(subject)
    end = sub.end_shown
    subscription = words.subscription_short(clock, username, pause=pause,
                                            pause_until=None if sub.pause is None else sub.pause.until,
                                            expired=sub.status == "expired", end=end, warned=sub.warned)
    traffic = words.traffic_short(usage.month.rx + usage.month.tx, usage.limit, usage.bonus)
    tail = words.held_tail(len(held), _owner(held))
    # «не мерили» — ещё не «лежит»: красная строка только по замеру
    text = words.main_text(who.name, words.server_line(alive.ok is not False, rf), access, subscription, traffic,
                           words.devices_short(seat.used, seat.limit, tail))
    markup = kb.client_main(has_devices=seat.used > 0 or bool(held), rf_visible=bool(rf), profile=profile,
                            can_add=seat.free)
    return text, markup


__all__ = ["party_owner", "render", "rf_state"]
