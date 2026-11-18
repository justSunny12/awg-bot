"""_bonus.py — правило добавки при исчерпании предела профиля: разбор записи («N» | «N%» | «N% M» | «0»)
и сколько байт выдать.

Подписи экранов и строки уведомлений — у интерфейса: здесь только числа.
"""
from __future__ import annotations

import math
import re
from typing import Final

from awgbot.agent.traffic.model import BONUS, Bonus
from awgbot.proto.errors import ApiError

GB: Final = 1024 ** 3                                    # «ГБ» установки — двоичный
DEFAULT_GB: Final = 100                                  # испорченная запись в настройках — как прежде
MAX_GB: Final = 100000

_RE: Final = re.compile(r"^\s*(\d{1,6})\s*(%)?(?:\s+(\d{1,6}))?\s*$")


def parse(raw: object) -> Bonus:
    """Ввод или значение настройки → `Bonus`. «50» — 50 ГБ, «10%» — процент, «10% 50» — процент не
    больше 50 ГБ, «0» — выключено. Иное — `ValueError`."""
    m = _RE.match(str(raw if raw is not None else ""))
    if not m:
        raise ValueError(raw)
    n, pct, cap = int(m.group(1)), bool(m.group(2)), m.group(3)
    if not pct:
        if cap is not None or not 0 <= n <= MAX_GB:
            raise ValueError(raw)
        return Bonus("off") if n == 0 else Bonus("gb", gb=n)
    if not 1 <= n <= 100:
        raise ValueError(raw)
    if cap is None:
        return Bonus("pct", pct=n)
    c = int(cap)
    if not 1 <= c <= MAX_GB:
        raise ValueError(raw)
    return Bonus("pct_cap", pct=n, cap=c)


def current(raw: object) -> Bonus:
    """Значение настройки; испорченное — умолчание (100 ГБ)."""
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)                                   # «50.0», вписанное руками, — это 50
    if isinstance(raw, bool):
        return Bonus("gb", gb=DEFAULT_GB)
    try:
        return parse(raw)
    except ValueError:
        return Bonus("gb", gb=DEFAULT_GB)


def stored(spec: Bonus) -> int | str:
    """Значение для файла настроек: число — «ГБ» и выключено, строка — проценты (так его читают и
    прежние файлы: «100» — это 100 ГБ)."""
    if spec.kind == "off":
        return 0
    if spec.kind == "gb":
        return spec.gb
    if spec.kind == "pct":
        return f"{spec.pct}%"
    return f"{spec.pct}% {spec.cap}"


def check(word: str) -> int | str:
    """Проверка владельца ключа добавки: слово ввода → значение для файла; не разобрано —
    `failed{bonus}`."""
    try:
        return stored(parse(word))
    except ValueError:
        raise ApiError("failed", {"why": BONUS}) from None


def bytes_for(spec: Bonus, limit: int) -> int:
    """Сколько байт выдать профилю с месячным пределом `limit`. Предела нет или добавка выключена —
    0. Проценты — вверх до целых ГБ; «N%» — не больше половины предела, «N% M» — не больше M ГБ."""
    if spec.kind == "off" or limit <= 0:
        return 0
    if spec.kind == "gb":
        return spec.gb * GB
    raw = limit * spec.pct / 100
    up = math.ceil(raw / GB) * GB
    if spec.kind == "pct":
        return int(min(up, limit // 2))
    return int(min(up, spec.cap * GB))


__all__ = ["DEFAULT_GB", "GB", "MAX_GB", "bytes_for", "check", "current", "parse", "stored"]
