"""reserve_rf.py — часть пакета notices (см. __init__): РФ-доступ через второй
сервер (Т-РТ6…Т-РТ11) — админу просящего и админу транзитного.

Тексты — у текстов резерва (`render/reserve/rf.py`); здесь прежние имена: те же
объекты, а тексты с моментом — прежней подписью, пояс показа берут сами."""
from __future__ import annotations

from awgbot.render.reserve import rf as _rf
from awgbot.render.reserve.rf import rf_peer_done, rf_transit_back, rf_transit_lost  # noqa: F401  — те же объекты
from awgbot.util import timeutil

from .reserve_fmt import _e, _n, _when  # noqa: F401  — прежние имена модуля


def rf_transit_on(reserve: str, since: str, until: str) -> str:
    return _rf.rf_transit_on(reserve, since, until, tz=timeutil.TZ)


def rf_peer_use(primary: str, since: str) -> str:
    return _rf.rf_peer_use(primary, since, tz=timeutil.TZ)
