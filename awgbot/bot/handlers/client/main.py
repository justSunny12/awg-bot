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
from awgbot.agent.devices.model import Held, Seat
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Subject
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.bot.agent import Link
from awgbot.bot.keyboards import client as kb
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.middleware import CLIENT
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.panel import client as words


def rf_state(subject: Subject) -> words.Rf:
    """Доступ через шлюзы глазами субъекта (общее с главной держателя): пусто — не выдан ни на одном его
    устройстве."""
    if not any(s.allowed for s in subject.devices if not s.gateway):
        return ""
    if not subject.on:
        return "off"
    return "up" if subject.state == "up" else "down"


def closed_by(closure: Closure, sub: Sub) -> words.Closed:
    """Почему доступа нет — от самой сильной причины: блокировку администратора не снимет ни сброс трафика, ни
    конец паузы."""
    if "admin_notified" in closure.reasons:
        return "admin"
    if "traffic_profile" in closure.reasons:
        return "traffic"
    return "paused" if sub.pause is not None else ""


def ending(sub: Sub) -> words.Ending:
    """О чём подписка просит сказать на главной: идёт пауза (её срок заморожен — «истекает» было бы неправдой),
    истекла, скоро кончится; иначе — ни о чём."""
    if sub.pause is not None:
        return "paused" if sub.pause.mode == "user" else "halted"
    if sub.status == "expired":
        return "expired"
    return "expiring" if sub.warned and sub.end_shown is not None else ""


async def render(*, who: Who, link: Link, clock: Clock, **_: Any) -> tuple[str, InlineKeyboardMarkup]:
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
    rf = rf_state(subject)
    access = words.access_line(clock, closed_by(closure, sub), resets_at=usage.resets_at,
                               pause_until=None if sub.pause is None else sub.pause.until)
    # «не мерили» — ещё не «лежит»: красная строка только по замеру
    rows = [words.server_fact(alive.ok is not False)]
    if rf:
        rows.append(words.rf_fact(rf, "" if sub.status == "expired" else kb.rf_tune(profile)))
    rows.append(words.traffic_fact(usage.month.rx + usage.month.tx, usage.limit, usage.bonus))
    some = seat.used > 0 or bool(held)
    owners = {row.owner.profile: row.owner.name for row in held}
    count = words.devices_count(seat.used, seat.limit, len(held), next(iter(owners.values())) if len(owners) == 1 else None)
    rows.append((words.DEVICES, kb.devices_door(count) if some else words.no_devices(seat.limit)))
    pause = sub.pause
    text = words.main_page(who.name, access, rows, words.ending_fold(
        clock, ending(sub), end=sub.end_shown, balance=int(sub.pause_balance), until=None if pause is None else pause.until,
        frozen_s=0 if pause is None else int(pause.frozen_s)), kb.main_row(has_devices=some, can_add=seat.free))
    under = bar(CLIENT, "home", gateways=False, at_root=True)
    assert under is not None
    return text, under


__all__ = ["closed_by", "ending", "render", "rf_state"]
