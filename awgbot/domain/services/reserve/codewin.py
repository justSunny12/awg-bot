"""codewin.py — часть пакета reserve (см. __init__): окно аварийного кода —
приём кода админа основы в боте резерва, когда голосов для переезда не
хватает. Окно открывает и закрывает кандидат кворума (quorum/candidate: в ходе
решения точек не хватило; вне решения — свой «не вижу», никто не видит,
большинства «нет» нет, Т-К21), ничья кворума — тихо (quorum/tie: тревогу с
кнопкой кода шлёт сама), и запасной сигнал по линку пары, когда линия без
кворума. Код из чата роли — транзитом в процесс открытия (M и K собирает
только он); итог — ответом на сообщение по ходу процесса (codewait), иначе
уведомлением (`reserve_code_failed`). Три попытки в час; нечитаемый ввод
попыткой не считается (`garbled`). Окно закрывается ДО запуска процесса
открытия. Окно, открывшееся снова в том же эпизоде: уведомление резерву не
повторяется, админу основы — ещё раз без звука (код ему снова нужен).

Тело — в модуле агента `awgbot.agent.reserve.opening.codewin`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.opening import codewin as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'codewait': ('awgbot.domain.services.reserve', 'codewait'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'open_fail_pre_m': ('awgbot.domain.services.reserve.inbound', 'open_fail_pre_m'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveCodeWindowMixin = _wire.mixin('ReserveCodeWindowMixin', _m, '',
    methods=(
        'reserve_code_window', 'reserve_code_window_set', 'reserve_code_link_watch',
        'reserve_code_window_quiet', '_code_block', 'reserve_code_in', '_code_try_failed',
        'reserve_code_failed', '_rn', '_code_window_to', '_code_window_roles', 'answered_here',
    ),
    statics=(
        '_code_reason_wrong', '_code_tries',
    ),
)
sys.modules[__name__] = _m
