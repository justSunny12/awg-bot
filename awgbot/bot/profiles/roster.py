"""roster.py — общее трёх списков профилей администратора («Все», «🟢», «🟡»): чтения одной пачкой, счётчики отбора, дверь
профиля, его места и склейка экрана.

Чего бот не решает: кто «на связи» — опорный момент опроса (`traffic.online`), кому подписка «истекает» —
`subscription.expiring`, закрыт ли профиль и чем — `blocks.profiles`. Места считаются по всем записям устройств разом
(`devices.all`, видимая запись пары): чтение мест по профилю — вызов на каждую строку. Счёт отбора требует всех
профилей, поэтому страницы `users.list` читаются до конца.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Expiring
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Online
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import paging, reads
from awgbot.bot.agent import Link
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.keyboards.profiles import roster as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.proto.client import Call
from awgbot.render import profile as profile_words
from awgbot.render.lists import page_label
from awgbot.render.profiles import roster as words
from awgbot.render.textfmt import rich

T = TypeVar("T")


@dataclass(frozen=True)
class Roster:
    people: list[Profile]                # владельцы вместе с администратором, в порядке списка агента
    online: list[Online]
    closed: dict[int, frozenset[str]]
    expiring: list[Expiring]
    devices: dict[int, Device]           # видимые записи по номеру
    seats: Counter[int]                  # занято мест по профилю
    slots: list[Slot]
    more: list[Any]                      # ответы чтений, которые добавил список

    @property
    def owners(self) -> list[Profile]:
        """Без профиля администратора: его устройства и доступ — на главной."""
        return [p for p in self.people if not p.admin]

    @property
    def connected(self) -> set[int]:
        """Профили на связи; устройства без владельца профиля не дают."""
        return {int(o.profile) for o in self.online if o.profile is not None}


async def read(link: Link, *more: Call) -> Roster:
    users = link.of(users_api.Api, "users")
    got = reads.batch_ok(await link.batch(
        users.list.call("name", 0, reads.PAGE), link.of(traffic_api.Api, "traffic").online.call(),
        link.of(blocks_api.Api, "blocks").profiles.call(),
        link.of(subscription_api.Api, "subscription").expiring.call(),
        link.of(devices_api.Api, "devices").all.call(), link.of(slots_api.Api, "slots").list.call(), *more), NO_PROFILE)
    people: list[Profile] = []
    async for page in reads.pages(lambda after: users.list("name", after, reads.PAGE), got[0]):
        people += [p for p in page.items if p.kind == "owner"]
    devices: list[Device] = [d for d in got[4] if d.visible]
    return Roster(people=people, online=got[1], closed={int(c.profile): frozenset(c.reasons) for c in got[2]},
                  expiring=got[3], devices={int(d.id): d for d in devices},
                  seats=Counter(int(d.profile) for d in devices), slots=got[5], more=got[6:])


def name(p: Profile) -> str:
    return profile_words.title(p.name, admin=p.admin)


def door(r: Roster, p: Profile, *, expired: bool = False) -> str:
    """Дверь «значок имя»."""
    n = int(p.id)
    icon = words.state_icon(reasons=r.closed.get(n, frozenset()), expired=expired, pending=p.state == "pending",
                            online=n in r.connected)
    return kb.door(n, words.entry(icon, name(p)), admin=p.admin)


def seats(r: Roster, p: Profile) -> str:
    return words.seats(r.seats[int(p.id)], int(p.device_limit))


def cut(rows: Sequence[T], place: Place | None, which: kb.Which, whole: int = paging.WHOLE) -> tuple[Sequence[T], tuple[int, int]]:
    """Строки запомненной страницы и (номер, всего страниц)."""
    chunk, cur, total = paging.cut(rows, paging.page_of(place, which), whole)
    return chunk, (cur, total)


def screen(r: Roster, which: kb.Which, page: tuple[int, int], *body: str) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель): путь, отбор и тело; отбор стоит на месте самого раздела — панель отмечает его корень."""
    under = bar(ADMIN, "profiles", gateways=bool(r.slots), at_root=True)
    assert under is not None
    return "".join([rich.path(*steps(ADMIN, "profiles"), page=page_label(*page)),
                    kb.filters(which, len(r.owners), len(r.connected), len(r.expiring)), *body]), under


__all__ = ["Roster", "cut", "door", "name", "read", "screen", "seats"]
