"""common.py — помощники раздела устройств администратора: устройство по номеру, таблица «устройства нет», ручные
причины блокировки, цель «⬅️ Назад» по принадлежности устройства.

Устройство по номеру читается двумя способами, оба здесь: `device` — отказ «устройства нет» наружу, его ловит
обработчик своей таблицей; `device_of` — `None`, для вида реестра и развилки «нет — другой экран». Таблица
«устройства нет» одна на раздел (`GONE`): таблица модуля — только она и свои коды поверх, иначе одно и то же
пропавшее устройство на одном экране говорит одно, на соседнем — другое. Профиля нет у экранов профиля и у старой
«Выдать конфиг» — та же всплывашка, что у нажатия на профиль в списке (`PROFILE_GONE`, поверх `GONE`: чтения этих
экранов отказа «устройства нет» не дают, а таблица у них одна).

«⬅️ Назад» карточки устройства и экран после его удаления ведут туда, откуда устройство видно: без профиля (служебный
владелец) — список устройств без профиля, своё — «📱 Мои устройства», иначе — карточка профиля-владельца.

Списки устройств профиля идут порядком заведения (`by_creation`), как прежняя версия: договор отдаёт страницы по
номеру, а номер и время заведения расходятся, когда часы переводили назад. Шлюзы поднимает вверх клавиатура.
"""
from __future__ import annotations

from datetime import datetime
from typing import Final, Sequence, get_args

from awgbot.agent.blocks.model import ManualDevice
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors
from awgbot.bot.agent import Link
from awgbot.proto.errors import RemoteError
from awgbot.render.textfmt.atoms import Toast

GONE: Final = {NO_DEVICE: Toast.no_device}         # устройства нет — нажатию всплывашка
PROFILE_GONE: Final = {**GONE, NO_PROFILE: Toast.no_profile}   # экраны профиля и старая «Выдать конфиг»
MANUAL: Final[tuple[str, ...]] = get_args(ManualDevice)      # ручные причины блокировки устройства, по порядку договора
DEVICE: Final = "dev"                               # цель кнопок блокировки — устройство

# виды реестра экранов — цели «⬅️ Назад»
UNASSIGNED: Final = "unassigned"
MINE: Final = "devices"
PROFILE: Final = "cl"


async def device(link: Link, n: int) -> Device:
    """Устройство по номеру; нет его — отказ `no_device` наружу."""
    got: Device = await link.of(devices_api.Api, "devices").get(n)
    return got


async def device_of(link: Link, n: int) -> Device | None:
    """Устройство по номеру; нет его — `None`."""
    try:
        return await device(link, n)
    except RemoteError as e:
        if errors.why(e) == NO_DEVICE:
            return None
        raise


def back_of(owner: int | None, admin: int | None, service: int | None) -> tuple[str, int]:
    """Цель «⬅️ Назад» (вид реестра, номер) по владельцу устройства: служебный (или владельца нет) — без профиля,
    профиль администратора — свои устройства, иначе — карточка владельца. Служебный проверяется первым, как в
    прежней версии."""
    if owner is None or owner == service:
        return UNASSIGNED, 0
    if owner == admin:
        return MINE, 0
    return PROFILE, int(owner)


def by_creation(devices: Sequence[Device]) -> list[Device]:
    """Устройства порядком заведения; заведённые в одну секунду — по номеру."""
    return sorted(devices, key=lambda d: (datetime.fromisoformat(d.created_at), int(d.id)))


__all__ = ["DEVICE", "GONE", "MANUAL", "MINE", "PROFILE", "PROFILE_GONE", "UNASSIGNED", "back_of", "by_creation",
           "device", "device_of"]
