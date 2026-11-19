"""Приросты журнала пары с месяцем пачки (`deltas_apply(batch, month)`): пачка нынешнего месяца — в счётчики, пачка
прошлого месяца, доехавшая после сброса, — в архив того месяца и в период.

Архив месяца договором не читается (у `Api` чтения истории нет) — строки `traffic_monthly` читаются запросом к базе
модуля.

Цена ошибки: дельта, снятая до сброса и сложенная в счётчики после него, — расход прошлого месяца съедает предел
нового, устройство закрывается раньше срока; дельта, потерянная мимо архива, — помесячная история занижена; дельта
прошлого месяца мимо периода — период подписки занижен; опоздавшая пачка, откатившая отметку связи, — устройство
«не на связи», хотя на связи.
"""
from __future__ import annotations

from datetime import timedelta

from awgbot.agent.traffic.model import Delta

from ._make import moment

NOW_MONTH = "2026-01"                                     # месяц часов стенда (`T0`)


def _d(device: int, rx: int, tx: int = 0, rf_rx: int = 0, rf_tx: int = 0, hs=None) -> Delta:
    return Delta(device=device, rx=rx, tx=tx, rf_rx=rf_rx, rf_tx=rf_tx, handshake=hs)


def _archive(w, month: str) -> list[tuple]:
    return [tuple(r) for r in w.kernel.conn().execute(
        "SELECT device_id, client_id, rx, tx, rf_rx, rf_tx FROM traffic_monthly WHERE month = ? ORDER BY device_id",
        (month,))]


def test_a_batch_of_the_current_month_lands_in_the_month_and_the_period(w):
    p = w.user(700)
    d = w.dev(p)
    got = w.traffic.deltas_apply([_d(d, 100, 40, rf_rx=7, rf_tx=3)], NOW_MONTH)
    assert got.rows == 1
    u = w.traffic.of_device(d)
    assert (u.month.rx, u.month.tx, u.period.rx, u.period.tx) == (100, 40, 100, 40)
    assert _archive(w, NOW_MONTH) == [], "пачка нынешнего месяца ушла в архив"


def test_a_batch_of_the_reset_month_after_the_reset_lands_in_the_month(w):
    p = w.user(700)
    d = w.dev(p)
    w.traffic.month_reset("2026-02")
    w.traffic.deltas_apply([_d(d, 100)], "2026-02")
    assert w.month(d) == (100, 0), "пачка месяца последнего сброса — не в счётчики месяца"


def test_a_batch_of_the_last_month_after_the_reset_goes_to_its_archive_and_the_period(w):
    p = w.user(700)
    d = w.dev(p)
    w.traffic.month_reset("2026-02")
    got = w.traffic.deltas_apply([_d(d, 100, 40, rf_rx=7, rf_tx=3)], NOW_MONTH)
    assert got.rows == 1
    u = w.traffic.of_device(d)
    assert (u.month.rx, u.month.tx) == (0, 0), "дельта прошлого месяца легла в счётчики после сброса"
    assert (u.period.rx, u.period.tx) == (100, 40), "дельта прошлого месяца не в периоде"
    assert _archive(w, NOW_MONTH) == [(d, p, 100, 40, 7, 3)], "дельта прошлого месяца не в его архиве"


def test_a_second_batch_of_the_last_month_adds_to_the_same_archive_row(w):
    p = w.user(700)
    d = w.dev(p)
    w.traffic.month_reset("2026-02")
    w.traffic.deltas_apply([_d(d, 100)], NOW_MONTH)
    w.traffic.deltas_apply([_d(d, 5, 1)], NOW_MONTH)
    assert _archive(w, NOW_MONTH) == [(d, p, 105, 1, 0, 0)], "вторая пачка завела вторую строку архива"


def test_a_zero_batch_of_the_last_month_starts_no_archive_row(w):
    p = w.user(700)
    d = w.dev(p)
    w.traffic.month_reset("2026-02")
    w.traffic.deltas_apply([_d(d, 0)], NOW_MONTH)
    assert _archive(w, NOW_MONTH) == []


def test_a_late_batch_does_not_take_the_handshake_back(w):
    p = w.user(700)
    d = w.dev(p)
    fresh = moment(w.clock.now())
    old = moment(w.clock.now() - timedelta(hours=1))
    w.traffic.deltas_apply([_d(d, 1, hs=fresh)], NOW_MONTH)
    w.traffic.deltas_apply([_d(d, 1, hs=old)], NOW_MONTH)
    assert w.traffic.of_device(d).last_handshake == fresh, "опоздавшая пачка откатила отметку связи"
