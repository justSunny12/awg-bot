"""notes.py — часть пакета reserve агента (см. __init__): прежняя очередь заметок
о резерве (`pending_notes` в reserve.json). Заметки агента о резерве — события
очереди событий агента; записи прежней очереди, оставшиеся на диске после
обновления, первый такт разбирает строкой журнала каждую и снимает ключ — без
отправки.

Тело — в модуле агента `awgbot.agent.gw.reserve.notes`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import notes as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'log': ('awgbot.domain.gateway.base', 'log'),
})
_m.ReserveNotesMixin = _wire.mixin('ReserveNotesMixin', _m, '',
    methods=(
        'reserve_legacy_notes_drop',
    ),
)
sys.modules[__name__] = _m
