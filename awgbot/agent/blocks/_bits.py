"""_bits.py — как причины блокировки лежат в базе: маской, бит на причину.

Причин у цели бывает несколько сразу (истёк срок И исчерпан предел И закрыл администратор): одно
значение перетирало бы их, и снятие одной открыло бы то, что должно остаться закрытым. Маска хранит
все; доступ закрыт, пока она не ноль. Биты одни у профиля и устройства: причина профиля ложится на
его устройства тем же битом. Числа — как в базах прежних выпусков (их переносит программа переноса
теми же битами).
"""
from __future__ import annotations

from typing import Final, Iterable, Mapping

from awgbot.agent.blocks.model import Reason

BITS: Final[Mapping[Reason, int]] = {
    "expiry": 1,                 # подписка владельца истекла
    "traffic_device": 2,         # исчерпан предел трафика самого устройства
    "traffic_profile": 4,        # исчерпан предел трафика профиля (на устройствах — следом за профилем)
    "admin_silent": 8,           # вручную администратором, пользователю не видна
    "admin_notified": 16,        # вручную администратором, пользователю видна
    "user": 32,                  # устройство закрыл сам пользователь или держатель
    "paused": 64,                # подписка приостановлена (на устройствах — следом за профилем)
}
ALL: Final = sum(BITS.values())
PAUSED: Final = BITS["paused"]


def reasons_of(mask: int) -> list[Reason]:
    """Маска базы — словами договора, в порядке перечня."""
    return [word for word, bit in BITS.items() if mask & bit]


def mask_of(reasons: Iterable[Reason]) -> int:
    """Слова договора — маской базы."""
    return sum(BITS[r] for r in set(reasons))


__all__ = ["ALL", "BITS", "PAUSED", "mask_of", "reasons_of"]
