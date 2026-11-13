"""subscription.py — слова отказов модуля подписок: продление и правка дат периода у администратора.

Те же, что говорил прежний слой, когда отказ модуля проходил через его обёртку: продление — вида
периода нет в настройках (с его именем) или профиля нет; правка дат — профиля нет.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

from awgbot.bot.texts.refusals.users import unknown_period

WORDS: Final[Mapping[tuple[str, str], Union[str, Callable[[Mapping[str, object]], str]]]] = {
    ("subscription.extend", "kind"): lambda d: unknown_period(d.get("kind", "")),
    ("subscription.extend", "no_profile"): "Пользователь не найден",
    ("subscription.dates_put", "no_profile"): "Профиль не найден",
}

__all__ = ["WORDS"]
