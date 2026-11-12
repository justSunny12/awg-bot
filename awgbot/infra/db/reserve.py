"""Прежний путь хранилища пары (строка пары и месячный итог трафика через резерв) — тот же
модуль, что `awgbot/agent/reserve/pair/store.py`, а не копия: примесь `ReserveMixin` у
`Database` — оттуда, и подмена атрибута модуля по прежнему пути доходит до тела.

Здесь — то, чего модулю агента импортировать нельзя: часы показа прежнего слоя.
"""
from __future__ import annotations

import sys

from awgbot.util.timeutil import now_iso

from awgbot.agent.reserve.pair import store as _same

_same._now_iso = now_iso                            # прежде — `from awgbot.util.timeutil import now_iso as _now_iso`

sys.modules[__name__] = _same
