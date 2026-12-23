"""common.py — помощники раздела устройств администратора: таблица «профиля нет», ручные причины блокировки, цель
«⬅️ Назад» по принадлежности устройства. Устройство по номеру и таблица «устройства нет» — общие у ролей
(`bot/devices/read`).

Профиля нет у экранов профиля и у старой «Выдать конфиг» — та же всплывашка, что у нажатия на профиль в списке
(`PROFILE_GONE`, поверх `GONE`: чтения этих экранов отказа «устройства нет» не дают, а таблица у них одна).

«⬅️ Назад» карточки устройства и экран после его удаления ведут туда, откуда устройство видно: без профиля (служебный
владелец) — список устройств без профиля, своё — «📱 Мои устройства», иначе — карточка профиля-владельца.
"""
from __future__ import annotations

from typing import Final, get_args

from awgbot.agent.blocks.model import ManualDevice
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot.devices.read import GONE
from awgbot.render.textfmt.atoms import Toast

PROFILE_GONE: Final = {**GONE, NO_PROFILE: Toast.no_profile}   # экраны профиля и старая «Выдать конфиг»
MANUAL: Final[tuple[str, ...]] = get_args(ManualDevice)      # ручные причины блокировки устройства, по порядку договора
DEVICE: Final = "dev"                               # цель кнопок блокировки — устройство

# виды реестра экранов — цели «⬅️ Назад»
UNASSIGNED: Final = "unassigned"
MINE: Final = "devices"
PROFILE: Final = "cl"


def back_of(owner: int | None, admin: int | None, service: int | None) -> tuple[str, int]:
    """Цель «⬅️ Назад» (вид реестра, номер) по владельцу устройства: служебный (или владельца нет) — без профиля,
    профиль администратора — свои устройства, иначе — карточка владельца. Служебный проверяется первым, как в
    прежней версии."""
    if owner is None or owner == service:
        return UNASSIGNED, 0
    if owner == admin:
        return MINE, 0
    return PROFILE, int(owner)


__all__ = ["DEVICE", "MANUAL", "MINE", "PROFILE", "PROFILE_GONE", "UNASSIGNED", "back_of"]
