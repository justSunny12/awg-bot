"""presets.py — пресеты чисел вместо ввода: лимит устройств и трафика профиля, шаги нового профиля, предел
устройства.

Раскладка одна: числа по три в ряд, затем «∞ Без лимита» и «✏️ Другое», выход последним рядом — «⬅️ Назад» (под
приглашением к вводу, `CancelCB`, — «✖️ Отмена»). Тумблер «уведомить пользователя» — первым рядом на экранах правки
условий профиля администратором.
"""
from __future__ import annotations

from typing import Final, Iterable

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, ClientCB, PresetCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.render import chat

DEVS_PRESETS: Final = (1, 2, 3, 5, 10, 0)             # 0 — ∞
TRAFFIC_PRESETS: Final = (50, 100, 200, 500, 0)       # ГБ, 0 — ∞


def _label(kind: str, v: int) -> str:
    return chat.preset(v, gb=kind.endswith("traffic"))


def _cancelling(cancel_cb: ui.Cb) -> bool:
    packed = cancel_cb if isinstance(cancel_cb, str) else cancel_cb.pack()
    return packed.startswith(CancelCB.__prefix__ + ":")


def presets_kb(kind: str, ref: int, values: Iterable[int], cancel_cb: ui.Cb,
               notify: bool | None = None) -> InlineKeyboardMarkup:
    """Пресеты `values` (0 — без лимита) для `PresetCB(kind, ref)`; `cancel_cb` — выход; `notify` — тумблер
    первым рядом (`ClientCB(ntf_<kind>)`), `None` — без него."""
    seq = tuple(values)
    rows: list[list[ui.Button | None]] = list(
        ui.grid([(_label(kind, v), PresetCB(kind=kind, ref=ref, val=v)) for v in seq if v], 3))
    rows.append([(chat.PRESET_NO_LIMIT, PresetCB(kind=kind, ref=ref, val=0)) if 0 in seq else None,
                 (chat.PRESET_OTHER, PresetCB(kind=kind, ref=ref, val=-1))])
    packed = cancel_cb if isinstance(cancel_cb, str) else cancel_cb.pack()
    exit_btn = (chat.CANCEL, packed) if _cancelling(cancel_cb) else ui.back(cancel_cb)
    head = notify_toggle(bool(notify), ClientCB(action=f"ntf_{kind}", client_id=ref)) if notify is not None else None
    return ui.rows(head, *rows, exit_btn)


__all__ = ["DEVS_PRESETS", "TRAFFIC_PRESETS", "presets_kb"]
