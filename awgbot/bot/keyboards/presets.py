"""presets.py — пресеты чисел вместо ввода, рядами слоя: лимит устройств и трафика профиля, шаги нового профиля, предел
трафика устройства (у трёх ролей один). Числа — рядом, под ними «∞», «✏️ Другое» и «Отмена».
"""
from __future__ import annotations

from typing import Final, Iterable

from awgbot.bot import ui
from awgbot.bot.callbacks import PresetCB
from awgbot.bot.inputs import GB
from awgbot.render import chat

DEVS_PRESETS: Final = (1, 2, 3, 5, 10, 0)             # 0 — ∞
TRAFFIC_PRESETS: Final = (50, 100, 200, 500, 0)       # ГБ, 0 — ∞
DEVICE: Final = "devlimit"                            # вид пресета предела устройства
DEVICE_PRESETS: Final = (10, 50, 100)                 # ГБ одному устройству, пока не выше предела профиля


def _label(kind: str, v: int) -> str:
    return chat.preset(v, gb=kind.endswith("traffic") or kind == DEVICE)


def device_presets(profile: int) -> tuple[int, ...]:
    """Пресеты предела устройства, ГБ, при пределе профиля `profile` байт (0 — без предела): не выше предела профиля и
    сам он, если его среди них нет; 0 — без своего предела — есть всегда."""
    if not profile:
        return (*DEVICE_PRESETS, 0)
    top = max(1, profile // GB)
    fit = tuple(v for v in DEVICE_PRESETS if v <= top)
    return (*fit, *(() if top in fit else (top,)), 0)


def bare(kind: str, ref: int, values: Iterable[int]) -> str:
    """Ряд чисел слоя без единицы: её называет заголовок."""
    return ui.row(*((chat.preset(v, gb=False), PresetCB(kind=kind, ref=ref, val=v)) for v in values))


def device_limit_rows(ref: int, profile: int, cancel: ui.Cb) -> str:
    """Слой предела трафика устройства `ref` (0 — ещё не заведённого) при пределе профиля `profile` байт: ряд чисел, под
    ним «∞», «✏️ Другое» и «Отмена». Без своего предела устройство живёт в пределе профиля, если он есть, — так кнопка и
    называется."""
    def to(value: int) -> PresetCB:
        return PresetCB(kind=DEVICE, ref=ref, val=value)
    none = chat.PRESET_AS_PROFILE if profile else chat.PRESET_NO_LIMIT
    return (ui.row(*((_label(DEVICE, v), to(v)) for v in device_presets(profile) if v))
            + ui.row((none, to(0)), (chat.PRESET_OTHER, to(-1)), (chat.NO, cancel)))


__all__ = ["DEVICE", "DEVICE_PRESETS", "DEVS_PRESETS", "TRAFFIC_PRESETS", "bare", "device_limit_rows", "device_presets"]
