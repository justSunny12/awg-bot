"""reserve_tail.py — часть пакета notices (см. __init__): уведомления журнала
данных резерва — хвост старой эпохи (Т-Ж4…Т-Ж6), строки Т-РУ5б о недошедших
правках, разрыв журнала при открытии, диск резерва.

Тексты — у текстов резерва (`render/reserve/tail.py`); здесь прежние имена: те
же объекты, а тексты с датой — прежней подписью, пояс показа берут сами."""
from __future__ import annotations

from awgbot.render.reserve import tail as _tail
from awgbot.render.reserve.tail import (TAIL_LINES_MAX, _TAIL_ACCOUNT, _TAIL_BYTES, _TAIL_DATES,  # noqa: F401  — те же объекты
                                        _TAIL_FIELDS, _TAIL_FLAGS, _TAIL_TAKEN, _TAIL_WORDS, _tail_subject, c9_dropped,
                                        follow_ok, follow_stalled, jrn_lost, jrn_mine_lost, keep_write_failed,
                                        open_gap, own_changes_lost, plural_ru, returned_without_guest_tail, tail_moved,
                                        tail_replaced,
                                        tail_self_failed, tail_sides, tail_snap_rest, tail_snap_title, tail_where)
from awgbot.util import timeutil

from .reserve_fmt import _e, _n  # noqa: F401  — прежние имена модуля


def _date_yy(iso: str) -> str:
    return _tail._date_yy(iso, tz=timeutil.TZ)


def _tail_value(col: str, v) -> str:
    return _tail._tail_value(col, v, tz=timeutil.TZ)


def tail_line(d: dict, profile: str, device: str, taken_by: str, reserve: str, variant: str, own: str = "") -> str:
    return _tail.tail_line(d, profile, device, taken_by, reserve, variant, tz=timeutil.TZ, own=own)
