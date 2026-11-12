"""Прежний путь части `policy` — тот же модуль, что `awgbot/agent/backups/merge/policy.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до тела.

Общие с журналом пары имена строк (`awgbot/util/dbnames.py`: свой id, ссылки,
уникальность) ставятся модулю его именами — те же объекты, что прежде давал импорт
уровня модуля."""
import sys

from awgbot.util.dbnames import OWN_ID, REFS, UNIQUE

from awgbot.agent.backups.merge import policy as _same

_same.OWN_ID = OWN_ID
_same.REFS = REFS
_same.UNIQUE = UNIQUE
sys.modules[__name__] = _same
