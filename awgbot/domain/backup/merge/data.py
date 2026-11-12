"""Прежний путь части `data` — тот же модуль, что `awgbot/agent/backups/merge/data.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до тела.

Соседи прежнего слоя ставятся модулю его именами: настройки установки и слотовые
ключи — сейчас, как их давал импорт уровня модуля; слой базы — в момент обращения,
как его давал импорт внутри функций."""
import sys

from awgbot.common import config
from awgbot.domain.services.gateway_link import slotkeys

from awgbot.agent.backups.merge import data as _same

from . import _Late

_same.config = config
_same.slotkeys = slotkeys
_same.Database = _Late("awgbot.infra.db", "Database")
sys.modules[__name__] = _same
