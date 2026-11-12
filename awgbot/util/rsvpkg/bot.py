"""Прежний путь части бота пакета переезда — тот же модуль, что
`awgbot/agent/reserve/package/bot.py`, а не копия: импорт отсюда отдаёт его, и
подмены атрибутов модуля (`replica_marked`, `assert_clean`) доходят до тела.

Соседи прежнего слоя ставятся модулю его именами — те же объекты, что прежде давал
импорт уровня модуля: имена таблиц и строк пары, метка переноса журнала гостя."""
import sys

from awgbot.util.dbnames import HISTORY_TABLES, HOST_TRIMMED, ROWS, rows_sql
from awgbot.util.rsvjrn import moved

from awgbot.agent.reserve.package import bot as _same

_same.moved = moved
_same.HISTORY_TABLES = HISTORY_TABLES
_same.HOST_TRIMMED = HOST_TRIMMED
_same.ROWS = ROWS
_same.rows_sql = rows_sql
sys.modules[__name__] = _same
