"""notes.py — часть пакета reserve агента (см. __init__): уведомления агента о
резерве с доставкой (Т-РА3, обход Telegram). Telegram агента идёт по
аплинку, а в момент события он может молчать — уведомление не должно
потеряться. `reserve_note` кладёт текст в очередь `pending_notes` reserve.json
(`store`), доставка снимает его, такт повторяет недоставленное раз в минуту
(первая попытка — сразу, повтор — не раньше минуты), пока оно ещё верно
(`cond`: пересылка открыта — проверяется в момент повтора) и не старше суток;
Т-РА3 со звуком — ещё и почтой (`critical`). Файл правится под замком
`STORE_LOCK` раздела. Срыв переезда (Т-РА5) — событием очереди событий
агента (`store`), не здесь.

Тело — в модуле агента `awgbot.agent.gw.reserve.notes`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import notes as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'rsvlink': ('awgbot.infra.gwguard', 'rsv'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveNotesMixin = _wire.mixin('ReserveNotesMixin', _m, '',
    methods=(
        'reserve_note', 'reserve_note_sent', 'reserve_notes_retry', '_notes_retry',
    ),
    statics=(
        '_note_still_true',
    ),
)
sys.modules[__name__] = _m
