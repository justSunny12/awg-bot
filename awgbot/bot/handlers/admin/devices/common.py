"""common.py — помощники раздела устройств администратора: таблица «профиля нет», ручные причины блокировки и экран
после удаления. Устройство по номеру и таблица «устройства нет» — общие у ролей
(`bot/devices/read`), карточка под слой — `bot/devices/card`.

Профиля нет у заведения профилю и у переноса — теми же словами, что у нажатия на профиль в списке (`PROFILE_GONE`, поверх
`GONE`).
"""
from __future__ import annotations

from typing import Final, get_args

from awgbot.agent.blocks.model import ManualDevice
from awgbot.agent.devices.model import GATEWAY
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot.devices import card
from awgbot.bot.devices.read import GONE
from awgbot.bot.keyboards.devices.terms import CARD
from awgbot.render.devices import terms
from awgbot.render.textfmt.atoms import Toast

PROFILE_GONE: Final = {**GONE, NO_PROFILE: Toast.no_profile}   # заведение профилю и перенос
MANUAL: Final[tuple[str, ...]] = get_args(ManualDevice)      # ручные причины блокировки устройства, по порядку договора
DEVICE: Final = "dev"                               # цель кнопок блокировки — устройство

# виды реестра экранов
UNASSIGNED: Final = "unassigned"
MINE: Final = "devices"
PROFILE: Final = "cl"

REFUSED: Final = {**GONE, GATEWAY: terms.GATEWAY_LOCKED}       # действия над устройством


def back(s: card.Seen) -> tuple[str, int]:
    """Вид реестра и номер экрана, откуда устройство видно: без владельца, свои устройства или карточка владельца."""
    return {"nobody": (UNASSIGNED, 0), "mine": (MINE, 0), "profile": (PROFILE, int(s.parties.owner.profile))}[s.whose]


__all__ = ["CARD", "DEVICE", "MANUAL", "MINE", "PROFILE", "PROFILE_GONE", "REFUSED", "UNASSIGNED", "back"]
