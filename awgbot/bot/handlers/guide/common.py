"""common.py — общее экранов раздела: смотрит ли гость, чьё устройство настраивают, выдача без выхода.

Под выдачу в гайде пользователю — только свои устройства (переданные ему другом здесь не показываются), гостю —
переданные ему. Выданное в гайде — без выхода (`finisher=None`): оно висит над «📶 Подключаемся», пока человек
настраивает приложение, и уходит уборкой служебных при выходе в меню.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device
from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.devices import issue
from awgbot.bot.keyboards.guide import route
from awgbot.bot.middleware import INVITED
from awgbot.render.guide import terms
from awgbot.render.textfmt.atoms import Toast

VIEW: Final = "guide"                               # вид реестра выбора; `ref` — вариант подключения
NOT_FOUND: Final = Toast.no_device                  # устройства из кнопки нет или оно не смотрящего


def guest(role: str) -> bool:
    return role == INVITED


def mine(d: Device, who: Who, held: bool) -> bool:
    """Устройство гайда: у гостя — переданное ему, у пользователя — своё."""
    if held:
        return who.holder is not None and d.holder == who.holder
    return who.profile is not None and d.profile == who.profile


def way(who: Who, held: bool) -> issue.Way:
    return issue.Way(button=lambda _action, device: DeviceCB(action=route.PICK, device_id=device),
                     menu=route.menu(held), nothing=terms.NONE_HELD if held else Toast.add_device_first,
                     held=held, finisher=None, mine=lambda d: mine(d, who, held))


__all__ = ["NOT_FOUND", "VIEW", "guest", "mine", "way"]
