"""common.py — помощники обзорных экранов: таблица «профиля нет», дверь в карточку профиля и панель под экраном."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.slots.model import Slot
from awgbot.agent.traffic.model import Flow
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.keyboards.profiles import roster
from awgbot.bot.middleware import ADMIN
from awgbot.render import profile
from awgbot.render.textfmt.atoms import Toast

GONE: Final = {NO_PROFILE: Toast.no_profile}       # экран профиля, которого нет: всплывашка, сообщение на месте


def flow(f: Flow) -> int:
    return int(f.rx) + int(f.tx)


def name(p: Profile) -> str:
    return profile.title(p.name, admin=p.admin)


def card(p: Profile) -> str:
    """Имя дверью в карточку; у администратора — в его устройства."""
    return roster.door(int(p.id), name(p), admin=p.admin)


def under(slots: Sequence[Slot]) -> InlineKeyboardMarkup:
    """Обзоры открывает главная: в панели отмечена она."""
    got = bar(ADMIN, "home", gateways=bool(slots), at_root=False)
    assert got is not None
    return got


__all__ = ["GONE", "card", "flow", "name", "under"]
