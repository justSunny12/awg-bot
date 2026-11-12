"""reserve_keep.py — часть пакета notices (см. __init__): приём пользователей
основы сорвался после того, как процесс открытия на резерве сменил её запись
DNS — зона не снимается (domain/services/reserve/inbound_keep, outbound_keep).

Тексты — у текстов резерва (`render/reserve/keep.py`); здесь прежние имена —
те же объекты."""
from __future__ import annotations

from awgbot.render.reserve.keep import (_RETRY, _TODO, hosting_without_bot, kept, peer_kept,  # noqa: F401  — те же объекты
                                        record_back, record_confirmed, record_unknown)

from .reserve_fmt import _e, _n  # noqa: F401  — прежние имена модуля
