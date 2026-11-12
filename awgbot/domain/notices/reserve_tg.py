"""reserve_tg.py — часть пакета notices (см. __init__): пул адресов Telegram
(анонсы сетей) и доставка вебхука бота основы на резерв (Т-РУ19, Т-РУ25).

Тексты — у текстов резерва (`render/reserve/tg.py`); здесь прежние имена: те же
объекты, а тексты с моментом — прежней подписью, пояс показа берут сами."""
from __future__ import annotations

from awgbot.render.reserve import tg as _tg
from awgbot.render.reserve.tg import (tg_pool_core_lost, tg_pool_ok, webhook_foreign_reserve,  # noqa: F401  — те же объекты
                                      webhook_restored_reserve)
from awgbot.util import timeutil

from .reserve_fmt import _e, _n, _when  # noqa: F401  — прежние имена модуля


def tg_pool_stale(since: str) -> str:
    return _tg.tg_pool_stale(since, tz=timeutil.TZ)


def _date(iso: str) -> str:
    return _tg._date(iso, tz=timeutil.TZ)


def webhook_stalled_reserve(primary: str, since: str, error: str, port: int) -> str:
    return _tg.webhook_stalled_reserve(primary, since, error, port, tz=timeutil.TZ)
