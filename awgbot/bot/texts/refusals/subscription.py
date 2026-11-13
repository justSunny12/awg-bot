"""subscription.py — слова отказов модуля подписок: продление и правка дат периода у администратора.

Те же, что говорил прежний слой, когда отказ модуля проходил через его обёртку: продление — вида
периода нет в настройках (с его именем) или профиля нет; правка дат — профиля нет.

Продление, которое агент не даёт: бессрочной подписке — срок ей задаёт «✏️ Изменить»; срок «∞» и
срок не длиннее отсрочки на экране продления не рисуются — нажать их можно только с экрана,
открытого до перемены (взята отсрочка), отсюда слова устаревшей кнопки.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

from awgbot.bot.texts.admin.profiles import EXTEND_FOREVER_TOAST
from awgbot.bot.texts.refusals.users import unknown_period
from awgbot.render.textfmt.atoms import Toast

WORDS: Final[Mapping[tuple[str, str], Union[str, Callable[[Mapping[str, object]], str]]]] = {
    ("subscription.extend", "kind"): lambda d: unknown_period(d.get("kind", "")),
    ("subscription.extend", "no_profile"): "Пользователь не найден",
    ("subscription.extend", "unlimited"): EXTEND_FOREVER_TOAST,
    ("subscription.extend", "open_pause"): EXTEND_FOREVER_TOAST,    # прежние слова: на открытой приостановке конца нет
    ("subscription.extend", "forever"): Toast.stale,
    ("subscription.extend", "debt"): Toast.stale,
    ("subscription.dates_put", "no_profile"): "Профиль не найден",
}

__all__ = ["WORDS"]
