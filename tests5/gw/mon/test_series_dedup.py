"""Записи серий монитора в каталоге поставки несут `dedup`: тревогу и отбой такт повторяет, пока они не
доставлены, — без ключа повтор перевыпускал бы ждущую строку и письмо по сроку не уходило бы никогда."""
from __future__ import annotations

from awgbot.agent.gw.mon.events import STREAK_EVENTS
from awgbot.proto import events_load


def test_every_series_record_has_dedup_in_the_shipped_catalog():
    cat = events_load.catalog()
    kinds = [k for pair in STREAK_EVENTS.values() for k in pair]
    assert len(kinds) == 14 and [k for k in kinds if cat[k].resolved("").dedup is None] == []
