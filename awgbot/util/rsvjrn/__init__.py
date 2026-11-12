"""Прежний путь журнала данных пары — тот же пакет, что `awgbot/agent/reserve/journal/store/`,
а не копия: `awgbot.util.rsvjrn` и каждая его часть (`awgbot.util.rsvjrn.apply`, `.segments` …)
отдают те же объекты модулей, и подмена атрибута по прежнему пути (`json_ok`,
`triggers._CAPTURE_FAILED`, `segments.SEG_MAX`, `opener.build`) доходит до тела.

Части здесь не лежат: имена частей — те же модули агента, записанные под прежними именами
до того, как прежний пакет сам станет пакетом агента (иначе импорт части по прежнему пути
нашёл бы файл в каталоге агента и собрал бы из него второй модуль).

Здесь же — то, чего частям агента импортировать нельзя: помощники прежнего слоя (имена строк
базы, общих для пары, часы показа, атомарная запись и чтение файлов). Имя, которое часть
прежде импортировала на уровне модуля, ставится значением сейчас; модуль, который она
импортировала внутри функции, — целиком (атрибут читается в момент вызова).
"""
from __future__ import annotations

import sys

from awgbot.util import dbnames, fsatomic, jsonfile, timeutil

from awgbot.agent.reserve.journal import store as _same
from awgbot.agent.reserve.journal.store import (admit, apply, classes, counts, event, foreign, moments, moved, opener,
                                                rebase, segments, triggers)

# части прежнего пакета — по порядку файлов прежнего каталога
PARTS = (admit, apply, classes, counts, event, foreign, moments, moved, opener, rebase, segments, triggers)

admit.rows_ok = dbnames.rows_ok
apply.OWN_ID, apply.rows_sql = dbnames.OWN_ID, dbnames.rows_sql
classes.HOST_TRIMMED = dbnames.HOST_TRIMMED
counts.timeutil = timeutil
opener.jsonfile, opener.timeutil = jsonfile, timeutil
rebase.OWN_ID, rebase.REFS, rebase.UNIQUE = dbnames.OWN_ID, dbnames.REFS, dbnames.UNIQUE
rebase.ref_holds, rebase.refs_from, rebase.rows_sql = dbnames.ref_holds, dbnames.refs_from, dbnames.rows_sql
rebase.REMAPPED = rebase.OWN_ID                     # прежде — `REMAPPED = OWN_ID` в теле модуля
segments.fsatomic = fsatomic
triggers.rows_sql = dbnames.rows_sql

for _part in PARTS:
    sys.modules[f"{__name__}.{_part.__name__.rsplit('.', 1)[1]}"] = _part
sys.modules[__name__] = _same
