"""reserve_move.py — часть пакета notices (см. __init__): переезд и возврат
пользователей — админу резерва (у меня пользователи основы), админу основы
(пользователи на резерве; из гостя), итоги возврата и строки
Т-РУ5б, запись DNS, пользователям («переподключи VPN»), возврат без резерва
(С9) и снятый вебхук резерва.

Тексты — у текстов резерва (`render/reserve/move.py`); здесь прежние имена: те
же объекты, а тексты с моментом — прежней подписью, пояс показа и «сейчас» берут
сами."""
from __future__ import annotations

from awgbot.render.reserve import move as _move
from awgbot.render.reserve.move import (client_moved, dns_token_rotate, forced_home, forced_no_merge,  # noqa: F401  — те же объекты
                                        hosting_ended, hosting_failed, hosting_refused, hosting_without_bot,
                                        lost_device, lost_orphan, lost_profile, merge_failure, move_failed, plural_ru, primary_back,
                                        record_foreign, record_manual_forced, record_manual_needed, record_missing,
                                        record_multi,
                                        record_not_changed, record_own_unknown, return_failed, return_resumed,
                                        returned_home, returned_without_replica, take_tg_stuck,
                                        webhook_stuck_removed)
from awgbot.util import timeutil

from .reserve_fmt import _e, _n, _when  # noqa: F401  — прежние имена модуля


def hosting_started(primary: str, kind: str, since: str, extra: str = "") -> str:
    return _move.hosting_started(primary, kind, since, extra, tz=timeutil.TZ)


def moved_to_reserve(reserve: str, kind: str, since: str, dead_since: str = "", reserve_ip: str = "") -> str:
    return _move.moved_to_reserve(reserve, kind, since, dead_since, reserve_ip, tz=timeutil.TZ)


def client_returned(until: str) -> str:
    return _move.client_returned(until, tz=timeutil.TZ, now=timeutil.now)
