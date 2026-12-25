"""friend.py — главная держателя переданных устройств: чтения агента от его имени и склейка экрана.

Держит ли что-то и чей это профиль, бот берёт из ответа входа (`Who.held`), а переданное — одной пачкой чтений
от имени держателя по его номеру (`devices.held` — устройства с владельцем, `traffic.of_held` — их расход, в том же
порядке): у держателя без своего профиля роль одна — `holder`, и эти чтения открыты ему на своё.

Держатель видит то, что решает, работает ли VPN на переданном: сервер и доступ через шлюзы, почему доступа нет
и подписку владельца одним статусом, расход по устройствам. Срок владельца, его счёт паузы и отсрочки — не его
дело (`subscription.owner_terms` их и не отдаёт). Почему доступа нет — по причинам на профиле владельца
(`blocks.profile` держателю открыт): исчерпанный предел профиля, видимая пауза, истёкшая подписка, блокировка
с уведомлением; скрытые от держателя причины агент не отдаёт (`Closure.reasons` — видимые ему, скрытую
приостановку администратора не отдаёт и `owner_terms`).
"""
from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Held
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Subject
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import OwnerTerms
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.bot import reads
from awgbot.bot.agent import Link
from awgbot.bot.handlers.client.main import rf_state
from awgbot.bot.keyboards import client as kb
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.middleware import INVITED
from awgbot.proto.errors import RemoteError
from awgbot.render.panel import client as client_words
from awgbot.render.panel import holder as words


def _batch(got: list[Any]) -> list[Any]:
    for one in got:
        if isinstance(one, RemoteError):
            raise one
    return got


def _closed(closure: Closure, terms: OwnerTerms) -> tuple[words.Closed, str | None]:
    """(почему доступа нет, вид видимой паузы) — в порядке, в каком причина режет доступ держателю."""
    pause = terms.pause
    if "traffic_profile" in closure.reasons:
        return "traffic", pause
    if pause is not None:
        return "paused", pause
    # причину ставит такт сроков; конец периода, прошедший до такта, доступ ещё не закрыл
    if "expiry" in closure.reasons:
        return "expired", pause
    if "admin_notified" in closure.reasons:
        return "blocked", pause
    return "", pause


def _usage(held: list[Held], usage: list[DeviceUsage]) -> list[tuple[str, str]]:
    """Расход по каждому переданному — против предела устройства, иначе профиля владельца; без предела и без
    расхода — строки нет."""
    rows = [(int(one.device.id), str(one.device.name), int(u.month.rx + u.month.tx), int(u.limit or u.profile_limit))
            for one, u in zip(held, usage)]
    rows = [r for r in rows if r[2] or r[3]]
    return words.usage_facts(rows, kb.held_door(len(rows) - words.USAGE_SHOWN))


def _page(text: str) -> tuple[str, InlineKeyboardMarkup]:
    under = bar(INVITED, "home", gateways=False, at_root=True)
    assert under is not None
    return text, under


async def render(*, who: Who, link: Link, **_: Any) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель) главной держателя."""
    holder = who.holder
    assert holder is not None                     # слово маршрута `invited` — только у держателя
    if not who.held:
        return _page(words.empty_main(who.name))
    owner = who.held[0].owner                     # у держателя один владелец: устройства принимаются от одного
    got = _batch(await link.batch(
        link.of(routing_api.Api, "routing").subject.call(holder), link.of(peers_api.Service, "peers").alive.call(),
        link.of(subscription_api.Api, "subscription").owner_terms.call(owner),
        link.of(blocks_api.Api, "blocks").profile.call(owner), link.of(devices_api.Api, "devices").held.call(holder),
        link.of(traffic_api.Api, "traffic").of_held.call(holder)))
    subject: Subject = got[0]
    alive: Alive = got[1]
    terms: OwnerTerms = got[2]
    closure: Closure = got[3]
    held: list[Held] = got[4]
    usage: list[DeviceUsage] = got[5]
    if not held:                                  # всё переданное снято между входом и чтением
        return _page(words.empty_main(who.name))
    closed, pause = _closed(closure, terms)
    giver = reads.person(held[0].owner)
    # «не мерили» — ещё не «лежит»: красная строка только по замеру
    rows = [client_words.server_fact(alive.ok is not False)]
    if rf := rf_state(subject):
        rows.append(client_words.rf_fact(rf, kb.rf_tune(holder)))
    rows.append(words.terms_fact(giver, words.status_only(pause, terms.status == "expired")))
    rows += _usage(held, usage)
    return _page(client_words.main_page(who.name, words.closed_line(closed, giver), rows, "", kb.guest_row()))


__all__ = ["render"]
