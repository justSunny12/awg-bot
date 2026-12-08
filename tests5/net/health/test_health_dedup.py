"""Записи серий нагрузки в каталоге поставки несут `dedup` по ресурсу: тревогу и отбой такт повторяет, пока они
не доставлены, — без ключа повтор перевыпускал бы ждущую строку и письмо по сроку не уходило бы никогда."""
from __future__ import annotations

from awgbot.proto import events as ev, events_load

SERIES = (ev.evt_health_gateway_load_high, ev.evt_health_gateway_load_recovered, ev.evt_health_resource_high,
          ev.evt_health_resource_recovered)


def test_every_load_series_record_has_dedup_by_resource():
    cat = events_load.catalog()
    for kind in SERIES:
        dedup = cat[kind].resolved("cpu").dedup
        assert dedup is not None and dedup.key({}, "cpu") != dedup.key({}, "ram"), kind
