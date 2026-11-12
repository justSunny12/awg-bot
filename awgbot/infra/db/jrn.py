"""Прежний путь слоя базы журнала данных пары — тот же модуль, что
`awgbot/agent/reserve/journal/store/jrn.py`, а не копия: импорт отсюда отдаёт его, примесь
`JrnMixin` у `Database` — оттуда, и подмена атрибута модуля по прежнему пути доходит до тела.

Здесь — то, чего модулю агента импортировать нельзя: часы показа прежнего слоя. Операторы
журнала, которые зовут методы примеси, собираются прежним путём `awgbot.util.rsvjrn` — он
импортируется первым, чтобы их соседи были на месте до первого вызова.
"""
from __future__ import annotations

import sys

import awgbot.util.rsvjrn  # noqa: F401 — соседи операторов журнала ставятся при его импорте
from awgbot.util import timeutil

from awgbot.agent.reserve.journal.store import jrn as _same

_same._now_iso = timeutil.now_iso                   # прежде — `from awgbot.util.timeutil import now_iso as _now_iso`
_same.timeutil = timeutil                           # прежде — импорт внутри `_jrn_counts`

sys.modules[__name__] = _same
