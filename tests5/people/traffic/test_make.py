"""Самопроверка обвязки стенда верха области (`_make.py` трёх каталогов): календарь сборки, ядро за
`peers.show`, порты `Links` и `Replica`, почтовый ящик.

Цена ошибки: календарь стенда сдвигает месяц в поясе хранения — тесты сроков и сброса проверяют не то;
подставное ядро отдаёт пиры не по договору `peers` — тесты опроса падают по ошибке обвязки или, хуже,
проходят на отказе, который стенд не поднял.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.host import HostRefused

from ..devices._make import MAIN, NEXT
from ..subscription._make import Mail
from ..users._make import key
from ._make import ZONE, Links, Wg, acct_host, calendar, replica_port


def test_the_calendar_moves_a_month_in_the_display_zone():
    """31 января 23:00 по поясу показа: месяц от него — 28 февраля 23:00 (конец месяца календарно)."""
    add = calendar(ZONE)
    at = datetime(2026, 1, 31, 21, 0, tzinfo=STORE_TZ)      # 31.01 23:00 UTC+5
    end = add(at, "month", 0).astimezone(ZoneInfo(ZONE))
    assert (end.month, end.day, end.hour) == (2, 28, 23)


def test_the_calendar_differs_from_the_storage_zone_at_the_month_edge():
    at = datetime(2026, 1, 31, 23, 0, tzinfo=STORE_TZ)      # 01.02 01:00 UTC+5
    end = calendar(ZONE)(at, "month", 0).astimezone(ZoneInfo(ZONE))
    assert (end.month, end.day) == (3, 1), "месяц посчитан не от даты пояса показа"


@pytest.mark.parametrize("kind, days", [("day", 1), ("week", 7), ("year", 365)])
def test_the_calendar_steps(kind, days):
    at = datetime(2026, 3, 10, 12, 0, tzinfo=STORE_TZ)
    assert (calendar(ZONE)(at, kind, 60) - at).total_seconds() == days * 86400 + 60


def test_the_kernel_shows_what_was_put_and_forgets_the_gone():
    wg = Wg()
    wg.put(key(1), 10, 20)
    assert [(p.pub, p.rx, p.tx) for p in wg.api.show(MAIN)] == [(key(1), 10, 20)]
    wg.gone(key(1))
    assert wg.api.show(MAIN) == []


def test_the_kernel_lists_the_moving_interface_only_in_the_window():
    wg = Wg()
    assert [i.name for i in wg.api.ifaces()] == [MAIN]
    wg.moving = True
    assert [(i.name, i.role) for i in wg.api.ifaces()] == [(MAIN, "main"), (NEXT, "moving")]


def test_a_refused_interface_raises_and_the_other_answers():
    wg = Wg()
    wg.put(key(2), 1, 1, iface=NEXT)
    wg.refuse(MAIN)
    with pytest.raises(HostRefused):
        wg.api.show(MAIN)
    assert len(wg.api.show(NEXT)) == 1
    wg.heal()
    assert wg.api.show(MAIN) == []


def test_links_follow_the_test():
    links = Links()
    assert (links.port.rf_links(), links.port.rf_on(), links.port.pair_peer4()) == ([], False, None)
    links.links, links.peer4 = ["awglink"], "203.0.113.7"
    assert (links.port.rf_links(), links.port.rf_on(), links.port.pair_peer4()) == (["awglink"], True, "203.0.113.7")


def test_the_replica_answers_and_records():
    acct_host()                                           # исходы проходят кодек ответа службы хоста
    r = replica_port()
    r.noted([])
    r.month_reset("2026-02")
    assert r.ops() == ["noted", "month_reset"]


def test_the_mailbox_hands_out_letters_once():
    m = Mail()
    assert m.api.resume_where().enabled is False
    m.letter("DUMMY1234")
    assert [x.subject for x in m.api.unread_take()] == ["DUMMY1234"]
    assert m.api.unread_take() == []


# ── стенд области на настоящих нижних (до blocks) ────────────────────────────

def test_the_area_stand_stands_on_the_real_lower_modules(tmp_path):
    """Без модулей верха стенд собирается на нижних: профиль, устройство, его ключ в ядре, передача кодом."""
    from ._make import Area
    w = Area(tmp_path, upto="blocks")
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    assert w.tg_of(p) == 700
    w.counters(d, 10, 20)
    assert [(x.rx, x.tx) for x in w.wg.api.show(MAIN)] == [(10, 20)], "ключ записи не тот, что у пира"
    holder = w.hand(d, 700, 800)
    assert holder is not None and w.reasons(d) == []
    assert w.conf("devices").tz() == ZONE, "пояс показа стенда не дошёл до Conf.tz()"
    assert [n for n, _ in w.leaving.of("profile_leaving")] == []
