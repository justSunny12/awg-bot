"""compat.py — линия совместимости установки.

COMPAT_FLOOR — версия, ниже которой этот код не возвращается и чьих копий не
принимает. Это линия выпуска (`awgbot.proto.release.LINE`) — одно значение на
поставку, без отдельного числа здесь. Скрипты поставки читают её построчно из
маяка `awgbot/core/compat.py`; маяк сверяется с той же линией.
"""
from __future__ import annotations

from awgbot.common import version as _version
from awgbot.proto.release import LINE

COMPAT_FLOOR = LINE


def version_key(raw: str) -> tuple | None:
    """«3.4.0» → (3, 4, 0); четвёртая цифра — хотфикс; нечисловое — None.
    Копию с кодом сравнивают по X.Y.Z."""
    return _version.parse(str(raw or ""))


def below_floor(version: str, floor: str | None = None) -> bool:
    """Версия ниже `floor` (по умолчанию COMPAT_FLOOR — значение в момент вызова)
    или не читается."""
    have = version_key(version)
    return have is None or have[:3] < version_key(COMPAT_FLOOR if floor is None else floor)[:3]
