"""store.py — часть пакета reserve агента (см. __init__): раздел `reserve`
документа конфигурации на шлюзе — файл `/var/lib/awg-gw/reserve.json` (0600:
конфиг линка к резерву, адрес основы, состояние пересылки от основы с номером
переезда, адрес и имя резерва, имя записи, имя и слот основы, флаг `tg`;
точки ключа здесь нет — она в разделе `quorum`), подъём линка `awgrsv` скриптом (отказ — раздел принят, повтор
тактом раз в минуту, `link_pending`), решение «пересылка открыта или
закрыта», поле `rsv` снимка для сервера. Свои отметки хода (`_KEEP_KEYS`:
когда открыта пересылка, когда отдана точка ключа кворума, что сказано,
очередь уведомлений) новый документ не стирает.

Тело — в модуле агента `awgbot.agent.gw.reserve.section`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import section as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'jsonfile': ('awgbot.util', 'jsonfile'),
    'log': ('awgbot.domain.gateway.base', 'log'),
    'rsvlink': ('awgbot.infra.gwguard', 'rsv'),
    'timeutil': ('awgbot.util', 'timeutil'),
    # кортеж сетей Telegram перебирают, а не зовут: посредник «в момент обращения» ему не годится —
    # значение ставится при импорте (прежде бралось из того же модуля при вызове)
    'TG_OUT4': ('awgbot.infra.nftguard.common', 'TG_OUT4'),
})
_wire.late(_m, {
    'gwcfg': ('awgbot.domain', 'gwcfg'),
    'gwguard': ('awgbot.infra', 'gwguard'),
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveStoreMixin = _wire.mixin('ReserveStoreMixin', _m, '',
    methods=(
        'reserve_section', 'reserve_present', 'reserve_print', 'reserve_apply',
        'reserve_link_retry_tick', 'reserve_counters_cached', 'reserve_counters_reset',
        'reserve_remove', '_reserve_admin_ips_known', '_reserve_admin_ips', 'reserve_state_in',
        '_state_in_locked', '_share_mark_state', 'reserve_share_released', 'reserve_forward_decide',
        '_forward_decide_locked', '_reserve_sources', 'reserve_record_fact', 'reserve_panel_view',
        '_quorum_point_present', 'reserve_snapshot',
    ),
    statics=(
        '_uplink_conf_ip',
    ),
    consts=(
        '_RSV_STORE',
    ),
)
sys.modules[__name__] = _m
