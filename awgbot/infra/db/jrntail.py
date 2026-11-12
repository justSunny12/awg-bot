"""Прежний путь хвоста старой эпохи журнала в базе — тот же модуль, что
`awgbot/agent/reserve/journal/store/jrntail.py`, а не копия: примесь `JrnTailMixin` у `Database`
— оттуда, и подмена атрибута модуля по прежнему пути доходит до тела. Операторы журнала, которые
он зовёт, собираются прежним путём `awgbot.util.rsvjrn` — он импортируется первым."""
from __future__ import annotations

import sys

import awgbot.util.rsvjrn  # noqa: F401 — соседи операторов журнала ставятся при его импорте

from awgbot.agent.reserve.journal.store import jrntail as _same

sys.modules[__name__] = _same
