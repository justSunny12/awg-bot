"""Прежний путь части `reserve` — тот же модуль, что `awgbot/agent/backups/merge/reserve.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля (`merge`,
`_merge_state`, `_parent_present`) доходят до тела.

Соседи прежнего слоя ставятся модулю его именами — те же объекты, что прежде давал
импорт уровня модуля: часы показа, общие имена строк пары, белый список состояния
пакета. Правила колонок — прежний путь `policy`: он ставит им имена строк пары."""
import sys

from awgbot.util import timeutil
from awgbot.util.dbnames import ref_holds, refs_from, rows_sql
from awgbot.util.rsvpkg.bot import GUEST_STATE

from awgbot.agent.backups.merge import reserve as _same

from . import policy  # noqa: F401 — прежний путь правил колонок ставит им имена строк пары

_same.timeutil = timeutil
_same.ref_holds = ref_holds
_same.refs_from = refs_from
_same.rows_sql = rows_sql
_same.GUEST_STATE = GUEST_STATE
sys.modules[__name__] = _same
