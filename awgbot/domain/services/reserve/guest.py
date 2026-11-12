"""guest.py — часть пакета reserve (см. __init__): гость
(гостевой режим, `config.GUEST`).

Тело — в модуле агента `awgbot.agent.reserve.guest.guest`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.guest import guest as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'awg': ('awgbot.infra', 'awg'),
    'own_host': ('awgbot.domain.services.selfhost', 'own_host'),
    'return_mode': ('awgbot.domain.services.reserve.away', 'return_mode'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'schema_too_old': ('awgbot.util.rsvjrn', 'schema_too_old'),
    'seal': ('awgbot.util.rsvpkg', 'seal'),
})
_m.ReserveGuestMixin = _wire.mixin('ReserveGuestMixin', _m, '',
    methods=(
        'guest_install_refusals', 'guest_snapshot_hook_install', '_guest_snapshot_touch',
        'guest_snapshot_due', 'guest_snapshot_tick', 'guest_snapshot_bytes', '_guest_db_bytes',
        'guest_snapshot_at', 'guest_state_in', 'guest_tg_hold_clear', 'guest_state',
        'guest_devices_online', 'guest_screen_data', 'reserve_guest_state_view',
        'reserve_guest_webhook_in', 'guest_webhook_foreign', 'guest_webhook_ours',
        '_guest_hook_mark_write', 'guest_hook_foreign_load', 'guest_hook_foreign',
        'guest_hook_set_mark', 'guest_hook_was_set', 'guest_hook_watch_fast', 'guest_tg_may_take',
        'guest_blocks_to_send', 'guest_blocks_sent', 'guest_apply_blocks', 'guest_adopt_snapshot',
        'guest_can_return',
    ),
    statics=(
        '_guest_refuser',
    ),
    props=(
        'guest',
    ),
    consts=(
        'GUEST_BLOCKS_RESEND_S',
    ),
)
sys.modules[__name__] = _m
