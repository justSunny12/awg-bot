"""presets.py — пресеты чисел вместо ввода: лимит устройств и трафика профиля, шаги нового профиля, предел
трафика устройства (у трёх ролей один).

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
from awgbot.bot.inputs import GB
from awgbot.render import chat

DEVS_PRESETS: Final = (1, 2, 3, 5, 10, 0)             # 0 — ∞
TRAFFIC_PRESETS: Final = (50, 100, 200, 500, 0)       # ГБ, 0 — ∞
DEVICE: Final = "devlimit"                            # вид пресета предела устройства
DEVICE_PRESETS: Final = (10, 50, 100)                 # ГБ одному устройству, пока не выше предела профиля


def _label(kind: str, v: int) -> str:
    return chat.preset(v, gb=kind.endswith("traffic") or kind == DEVICE)


def _cancelling(cancel_cb: ui.Cb) -> bool:
    packed = cancel_cb if isinstance(cancel_cb, str) else cancel_cb.pack()
    return packed.startswith(CancelCB.__prefix__ + ":")


def device_presets(profile: int) -> tuple[int, ...]:
    """Пресеты предела устройства, ГБ, при пределе профиля `profile` байт (0 — без предела): не выше предела профиля и
    сам он, если его среди них нет; 0 — без своего предела — есть всегда."""
    if not profile:
        return (*DEVICE_PRESETS, 0)
    top = max(1, profile // GB)
    fit = tuple(v for v in DEVICE_PRESETS if v <= top)
    return (*fit, *(() if top in fit else (top,)), 0)


def presets_kb(kind: str, ref: int, values: Iterable[int], cancel_cb: ui.Cb,
               notify: bool | None = None, none: str = chat.PRESET_NO_LIMIT) -> InlineKeyboardMarkup:
    """Пресеты `values` (0 — без лимита, подпись — `none`) для `PresetCB(kind, ref)`; `cancel_cb` — выход; `notify` — тумблер
    первым рядом (`ClientCB(ntf_<kind>)`), `None` — без него."""
    seq = tuple(values)
    rows: list[list[ui.Button | None]] = list(
        ui.grid([(_label(kind, v), PresetCB(kind=kind, ref=ref, val=v)) for v in seq if v], 3))
    rows.append([(none, PresetCB(kind=kind, ref=ref, val=0)) if 0 in seq else None,
                 (chat.PRESET_OTHER, PresetCB(kind=kind, ref=ref, val=-1))])
    packed = cancel_cb if isinstance(cancel_cb, str) else cancel_cb.pack()
    exit_btn = (chat.CANCEL, packed) if _cancelling(cancel_cb) else ui.back(cancel_cb)
    head = notify_toggle(bool(notify), ClientCB(action=f"ntf_{kind}", client_id=ref)) if notify is not None else None
    return ui.rows(head, *rows, exit_btn)


def device_limit_kb(ref: int, profile: int, cancel_cb: ui.Cb) -> InlineKeyboardMarkup:
    """Предел трафика устройства `ref` (0 — ещё не заведённого) при пределе профиля `profile` байт: без своего предела
    устройство живёт в пределе профиля, если он есть, — так кнопка и называется."""
    return presets_kb(DEVICE, ref, device_presets(profile), cancel_cb,
                      none=chat.PRESET_AS_PROFILE if profile else chat.PRESET_NO_LIMIT)


def bare(kind: str, ref: int, values: Iterable[int]) -> str:
    """Ряд чисел слоя без единицы: её называет заголовок."""
    return ui.row(*((chat.preset(v, gb=False), PresetCB(kind=kind, ref=ref, val=v)) for v in values))


def device_limit_rows(ref: int, profile: int, cancel: ui.Cb) -> str:
    """То же слоем: ряд чисел, под ним «∞», «✏️ Другое» и «Отмена»."""
    def to(value: int) -> PresetCB:
        return PresetCB(kind=DEVICE, ref=ref, val=value)
    none = chat.PRESET_AS_PROFILE if profile else chat.PRESET_NO_LIMIT
    return (ui.row(*((_label(DEVICE, v), to(v)) for v in device_presets(profile) if v))
            + ui.row((none, to(0)), (chat.PRESET_OTHER, to(-1)), (chat.NO, cancel)))


__all__ = ["DEVICE", "DEVICE_PRESETS", "DEVS_PRESETS", "TRAFFIC_PRESETS", "bare", "device_limit_kb", "device_limit_rows", "device_presets",
           "presets_kb"]
