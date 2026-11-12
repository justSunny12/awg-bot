"""reserve_gw.py — часть пакета notices (см. __init__): шлюзы и резерв — связь
шлюзов с резервом (Т-РУ18, админу основы) и уведомления агента шлюза (Т-РА3,
Т-РА5, Т-К24).

Тексты — у текстов резерва (`render/reserve/gw.py`); здесь прежние имена: те же
объекты, а тексты с моментом — прежней подписью, пояс показа берут сами."""
from __future__ import annotations

from awgbot.render.reserve import gw as _gw
from awgbot.render.reserve.gw import gateway_reserve_up  # noqa: F401  — тот же объект
from awgbot.util import timeutil

from .reserve_fmt import _e, _n, _when  # noqa: F401  — прежние имена модуля


def gateway_reserve_down(gw: str, reserve: str, since: str = "") -> str:
    return _gw.gateway_reserve_down(gw, reserve, since, tz=timeutil.TZ)


def gateways_reserve_all_down(reserve: str, since: str = "") -> str:
    return _gw.gateways_reserve_all_down(reserve, since, tz=timeutil.TZ)


def gateway_moved(reserve: str, case: str, since: str, record: str = "", ip: str = "", others: dict | None = None) -> str:
    return _gw.gateway_moved(reserve, case, since, record, ip, others, tz=timeutil.TZ)


def gateway_tg_via(primary: str, reserve: str, since: str) -> str:
    return _gw.gateway_tg_via(primary, reserve, since, tz=timeutil.TZ)


def gateway_move_failed(reserve: str, since: str, reason: str) -> str:
    return _gw.gateway_move_failed(reserve, since, reason, tz=timeutil.TZ)
