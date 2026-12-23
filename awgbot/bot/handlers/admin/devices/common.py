"""common.py — помощники раздела устройств администратора: таблица «профиля нет», ручные причины блокировки, цель
«⬅️ Назад» по принадлежности устройства. Устройство по номеру и таблица «устройства нет» — общие у ролей
(`bot/devices/read`).

Профиля нет у экранов профиля и у старой «Выдать конфиг» — та же всплывашка, что у нажатия на профиль в списке
(`PROFILE_GONE`, поверх `GONE`: чтения этих экранов отказа «устройства нет» не дают, а таблица у них одна).

«⬅️ Назад» карточки устройства и экран после его удаления ведут туда, откуда устройство видно: без профиля (служебный
владелец) — список устройств без профиля, своё — «📱 Мои устройства», иначе — карточка профиля-владельца.
"""
from __future__ import annotations

from html import escape
from typing import Any, Final, get_args

from awgbot.agent.access.model import Who
from awgbot.agent.blocks.model import ManualDevice
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import GATEWAY, NO_DEVICE, Device, Parties
from awgbot.agent.traffic.model import OVER_PROFILE
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, links, reads, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.devices.read import GONE
from awgbot.proto.errors import RemoteError
from awgbot.render import profile as profile_words
from awgbot.render.devices import creation, terms
from awgbot.render.textfmt.atoms import Toast, fail
from awgbot.render.textfmt.base import profile_link

PROFILE_GONE: Final = {**GONE, NO_PROFILE: Toast.no_profile}   # экраны профиля и старая «Выдать конфиг»
MANUAL: Final[tuple[str, ...]] = get_args(ManualDevice)      # ручные причины блокировки устройства, по порядку договора
DEVICE: Final = "dev"                               # цель кнопок блокировки — устройство

# виды реестра экранов — цели «⬅️ Назад»
UNASSIGNED: Final = "unassigned"
MINE: Final = "devices"
PROFILE: Final = "cl"
CARD: Final = "dev"

REFUSED: Final = {**GONE, GATEWAY: terms.GATEWAY_LOCKED}       # действия над устройством


def back_of(owner: int | None, admin: int | None, service: int | None) -> tuple[str, int]:
    """Цель «⬅️ Назад» (вид реестра, номер) по владельцу устройства: служебный (или владельца нет) — без профиля,
    профиль администратора — свои устройства, иначе — карточка владельца. Служебный проверяется первым, как в
    прежней версии."""
    if owner is None or owner == service:
        return UNASSIGNED, 0
    if owner == admin:
        return MINE, 0
    return PROFILE, int(owner)


def theirs(who: Who, d: Device) -> bool:
    """Устройство чужого профиля: своё администратора и пир без профиля владельца не называют."""
    return not d.foreign and int(d.profile) != int(who.profile or 0)


def owner_link(port: Any, who: Who, d: Device, parties: Parties) -> str:
    """Владелец в скобках экранов действий — ссылкой на карточку профиля; своё и без профиля — пусто."""
    return profile_link(parties.owner.name, int(parties.owner.profile), links.bot_name(port), admin=False) \
        if theirs(who, d) else ""


def owner_name(who: Who, d: Device, parties: Parties) -> str:
    """Владелец в скобках всплывашек — текстом; своё и без профиля — пусто."""
    return str(parties.owner.name) if theirs(who, d) else ""


def owner_head(port: Any, who: Who, d: Device, parties: Parties) -> str:
    """Владелец в шапке карточки и в итоге переноса: ссылка на профиль, своё — имя; без профиля — пусто."""
    if d.foreign:
        return ""
    # своё — именем профиля администратора, как его называют списки (у него самого имени может не быть)
    return owner_link(port, who, d, parties) or escape(profile_words.title(parties.owner.name, admin=True))


def back_cb(who: Who, d: Device) -> ui.Cb:
    """«⬅️ Назад» карточки — туда, откуда устройство видно."""
    kind, ref = back_view(who, d)
    return ClientCB(action="open", client_id=ref) if kind == PROFILE else Menu(action=kind)


def back_view(who: Who, d: Device) -> tuple[str, int]:
    """Вид реестра, откуда устройство видно: без профиля, свои устройства или карточка профиля-владельца."""
    if d.foreign:
        return UNASSIGNED, 0
    return back_of(int(d.profile), who.profile, None)


async def sides(link: Link, n: int, *more: Any) -> list[Any]:
    """Устройство и его стороны, следом — чтения `more` той же пачкой; отказ — наружу."""
    devices = link.of(devices_api.Api, "devices")
    return reads.batch_ok(await link.batch(devices.get.call(n), devices.parties.call(n), *more), NO_DEVICE)


def over(e: RemoteError) -> str | None:
    """«⚠️ Не больше … — лимита профиля» по отказу `over_profile`: предел — нынешний, из отказа."""
    return fail(creation.over(int(str(e.data["limit"])))) if errors.why(e) == OVER_PROFILE else None


__all__ = ["CARD", "DEVICE", "MANUAL", "MINE", "PROFILE", "PROFILE_GONE", "REFUSED", "UNASSIGNED", "back_cb", "back_of",
           "back_view", "over", "owner_head", "owner_link", "owner_name", "sides", "theirs"]
