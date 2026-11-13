"""package.py — часть пакета reserve (см. __init__): пакет переезда — отметки,
сборка по событию и по таймеру, снимки `base-<gen>`, приём на стороне резерва.

Тело — в модуле агента `awgbot.agent.reserve.package.package`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.package import package as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'fsatomic': ('awgbot.util', 'fsatomic'),
    'pairproto': ('awgbot.util', 'pairproto'),
    'pkgbot': ('awgbot.util.rsvpkg', 'bot'),
    'pkgvpn': ('awgbot.util.rsvpkg', 'vpn'),
    'rsvjrn': ('awgbot.util', 'rsvjrn'),
    'seal': ('awgbot.util.rsvpkg', 'seal'),
    'textfmt': ('awgbot.util', 'textfmt'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'CONF_PATH': ('awgbot.infra.resolver', 'CONF_PATH'),
    'admindns': ('awgbot.infra', 'admindns'),
    'hostfiles': ('awgbot.infra', 'hostfiles'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReservePackageMixin = _wire.mixin('ReservePackageMixin', _m, '',
    methods=(
        'reserve_pkg_hook_install', '_reserve_pkg_touch', 'reserve_pkg_mark', '_pkg_timer_due',
        '_pkg_for_move', 'reserve_pkg_tick', 'reserve_pkg_sending_stale', '_pkg_ifaces',
        '_pkg_admin_addrs', '_pkg_journal', 'reserve_pkg_build', '_db_path', '_pkg_dns_envelope',
        '_pkg_store_base', '_pkg_prune_reps', '_pkg_prune_bases', 'reserve_pkg_ok',
        'reserve_pkg_bad', 'reserve_pkg_retry_clear', 'reserve_pkg_zone_freed',
        'reserve_pkg_resend_if_stale', 'reserve_pkg_in_present', 'reserve_pkg_in',
        'reserve_pkg_in_drop', 'reserve_pkg_in_prior_drop',
    ),
    statics=(
        '_pkg_timer_delay', '_pkg_dns_addrs', '_pkg_upstreams', 'pkg_too_big',
    ),
)
sys.modules[__name__] = _m
