"""Ряды слоёв «лимит» профиля: числа, под ними тумблер «уведомить», «✏️ Другое» и «Отмена»."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, PresetCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.bot.keyboards.presets import DEVS_PRESETS, TRAFFIC_PRESETS
from awgbot.bot.keyboards.profiles.terms import cancel
from awgbot.render import chat

DEVICES: Final = "cli_devs"             # вид пресета и диалога лимита устройств
TRAFFIC: Final = "cli_traffic"          # то же у лимита трафика
_VALUES: Final = {DEVICES: DEVS_PRESETS, TRAFFIC: TRAFFIC_PRESETS}


def toggle(kind: str) -> str:
    """Действие тумблера «уведомить» в слое `kind`."""
    return f"ntf_{kind}"


def rows(kind: str, profile: int, *, notify: bool) -> str:
    """Единицу чисел называет заголовок слоя."""
    def to(value: int) -> PresetCB:
        return PresetCB(kind=kind, ref=profile, val=value)
    return (ui.row(*((chat.preset(v, gb=False), to(v)) for v in _VALUES[kind]))
            + ui.row(notify_toggle(notify, ClientCB(action=toggle(kind), client_id=profile)), (chat.PRESET_OTHER, to(-1)),
                     cancel(profile)))


__all__ = ["DEVICES", "TRAFFIC", "rows", "toggle"]
