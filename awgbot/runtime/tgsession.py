"""Прежний путь сессии Bot API — тот же модуль, что `awgbot/bot/tg/session.py`, а не копия:
импорт отсюда отдаёт его, и подмена атрибута по прежнему имени (`make`, `RETRY_PAUSE_S`)
доходит до `renew` и до сессий, которые строит сборка процессов. Уйдёт вместе со сборкой
процессов в `runtime/main`.
"""
from __future__ import annotations

import sys

from awgbot.bot.tg import session as _same

sys.modules[__name__] = _same
