"""Тревога и отбой резолвера администратора в каталоге поставки несут `dedup`: владелец повторяет их, пока они не
доставлены, — без ключа повтор перевыпускал бы ждущую строку."""
from __future__ import annotations

from awgbot.proto import events as ev, events_load


def test_the_admin_resolver_pair_has_dedup():
    cat = events_load.catalog()
    for kind in (ev.evt_dns_admin_resolver_down, ev.evt_dns_admin_resolver_restored):
        assert cat[kind].resolved("").dedup is not None, kind
