"""Кнопки пользователя: слова и ряд главной."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, Menu, RoutingCB
from awgbot.bot.keyboards import issue
from awgbot.render.devices import terms as device_terms
from awgbot.render.panel import client as words


def main_row(*, has_devices: bool, can_add: bool) -> str:
    """Ряд главной: выдача, когда есть что выдавать, иначе — добавить первое устройство (пока есть место)."""
    if has_devices:
        return ui.row(*issue.menu_pairs())
    return ui.row((device_terms.ADD, DeviceCB(action="add"), "primary") if can_add else None)


def devices_door(label: str) -> str:
    return ui.word(label, Menu(action="devices"))


def rf_tune(profile: int) -> str:
    """«настроить» у строки доступа через шлюзы."""
    return ui.word(words.RF_TUNE, RoutingCB(action="panel", ref=profile))


__all__ = ["devices_door", "main_row", "rf_tune"]
