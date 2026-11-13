"""Прежний путь управления опросом Telegram — тот же модуль, что `awgbot/bot/tg/poll.py`, а
не копия: импорт отсюда отдаёт его, и подмена атрибута по прежнему имени (`POLL_TIMEOUT`,
`RECHECK_S`, `asyncio`, `PollControl.close`, `webhook_info`) доходит до кода опроса.

Здесь же — то, чего боту импортировать нельзя: исполнитель кортежей резерва, которому опрос
отдаёт действия снятой отметки пульта. Прежде он импортировался внутри функции — и сейчас
берётся в момент обращения. Уйдёт вместе со сборкой процессов в `runtime/main`.
"""
from __future__ import annotations

import sys
from typing import Any

from awgbot.bot.tg import poll as _same


class _RsvActions:
    """`awgbot.runtime.rsvactions` при каждом обращении: без кругового импорта при загрузке."""

    def __getattr__(self, name: str) -> Any:
        from awgbot.runtime import rsvactions
        return getattr(rsvactions, name)


_same.rsvactions = _RsvActions()
sys.modules[__name__] = _same
