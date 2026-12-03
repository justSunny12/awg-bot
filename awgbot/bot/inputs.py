"""inputs.py — разбор ввода человека, общий для обработчиков обеих ролей.

`parse_uint` — неотрицательное целое из текста сообщения или номера в колбэке. `str.isdigit()` пропускает «²»,
«⑤» и арабско-индийские цифры, а `int()` на них бросает `ValueError` — обработчик падал, и диалог висел в
состоянии ввода; очень длинное число проходило проверку и падало переполнением уже за ней. Здесь принимаются
только ASCII-цифры не длиннее девяти знаков и потолок по месту.

Потолки чисел и длины, которые уходят в договор агента, — из его аннотаций (`DEVICES_MAX` —
`users.model.DeviceLimit`, `NAME_MAX` — `users.model.Name`, `DEVICE_NAME_MAX` — `devices.model.Name`): ввод не по форме агенту не уходит (провод отверг бы
его до операции, и вместо переспроса человек увидел бы внутреннюю ошибку). Прочие потолки — защита от опечатки,
а не граница договора.
"""
from __future__ import annotations

import re
from typing import Final, get_args

from awgbot.agent.devices import model as devices_model
from awgbot.agent.users.model import DeviceLimit, Name
from awgbot.proto.types import Max

_UINT: Final = re.compile(r"[0-9]{1,9}")

TRAFFIC_GB_MAX: Final = 1_000_000     # лимит трафика, ГБ: больше — опечатка, не намерение
GB: Final = 2 ** 30                   # ГБ ввода → байты договора
DAYS_MAX: Final = 3650                # дни паузы и продления: десять лет
DEVICES_MAX: Final[int] = next(a.n for a in get_args(DeviceLimit) if isinstance(a, Max))
NAME_MAX: Final[int] = next(a.n for a in get_args(Name) if isinstance(a, Max))     # имя профиля, знаков
DEVICE_NAME_MAX: Final[int] = next(a.n for a in get_args(devices_model.Name) if isinstance(a, Max))   # имя устройства


def parse_uint(raw: object, lo: int = 0, hi: int | None = None) -> int | None:
    """Целое lo..hi из строки или `None`: не число, не ASCII-цифры, длиннее девяти знаков или вне границ.
    `None` → переспрос у вызывающего."""
    s = str(raw or "").strip()
    if not _UINT.fullmatch(s):
        return None
    value = int(s)
    if value < lo or (hi is not None and value > hi):
        return None
    return value


__all__ = ["DAYS_MAX", "DEVICES_MAX", "DEVICE_NAME_MAX", "GB", "NAME_MAX", "TRAFFIC_GB_MAX", "parse_uint"]
