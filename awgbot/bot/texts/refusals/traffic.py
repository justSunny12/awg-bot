"""traffic.py — слова отказов модуля трафика: предел устройства.

Предел устройства не выше предела профиля-владельца — правило агента (отказ `over_profile` с
пределом профиля в данных). Бот сверяет заранее и говорит те же слова, что говорили прежние
экраны предела: агент отказывает, когда предел профиля успели понизить между экраном и нажатием.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.bot.texts.client.devices import device_limit_over


def _over_profile(data: Mapping[str, object]) -> str:
    limit = data.get("limit")
    return device_limit_over(int(limit) if isinstance(limit, int) else 0)


WORDS: Final[Mapping[tuple[str, str], Callable[[Mapping[str, object]], str]]] = {
    ("traffic.limit_device_put", "over_profile"): _over_profile,
    # устройство для передачи заводится вместе с пределом: тот же отказ модуля трафика, те же слова
    ("devices.add_handover", "over_profile"): _over_profile,
}

__all__ = ["WORDS"]
