"""Вид коммитов `gw.host`: факты такта (`seen`) — данные, живость линка и месячный счёт — счётчики.

Цена ошибки: такт, где счётчики линка не сдвинулись (линк лежит, служба хоста молчит), даёт коммит «счётчики» —
`gw.channel.watch` не видит, что линк лёг, а после подъёма не видит перехода «лежал → жив»: сессия канала висит
на мёртвом соединении; кнопка «обновить» или перенос счёта с сервера будят такты, которым нечего делать.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.kernel.db import COUNTERS, DATA, Commit
from awgbot.agent.kernel.sched import Job, OnDemand
from tests5.kit.sched import ManualSched
from tests5.kit.stand import _order

from ._make import host_stand, make_probe, peers_of

WATCH = "gw.channel.watch"


def _commits(st) -> list[Commit]:
    got: list[Commit] = []
    st.kernel.on_commit(got.append)
    return got


def _host(got: list[Commit]) -> list[str]:
    return [c.kind for c in got if "gw.host" in c.owners]


def test_a_tick_with_still_counters_is_a_data_commit_of_gw_host(tmp_path):
    st, _ = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock, rx=100, tx=200))
    st.clock.shift(minutes=3)
    got = _commits(st)
    st.api.observed(make_probe(st.clock, up=False, alive=False, rx=100, tx=200))
    assert _host(got) == [DATA], [(c.kind, sorted(c.owners)) for c in got]


def test_a_tick_with_unread_counters_is_a_data_commit_of_gw_host(tmp_path):
    st, _ = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock, rx=100, tx=200))
    st.clock.shift(minutes=3)
    got = _commits(st)
    p = make_probe(st.clock)
    st.api.observed(replace(p, link=replace(p.link, handshake="unknown", up=False, alive=False)))
    assert _host(got) == [DATA], [(c.kind, sorted(c.owners)) for c in got]


def test_the_refresh_button_is_a_counters_commit(tmp_path):
    st, _ = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock, rx=100, tx=200))
    st.clock.shift(minutes=1)
    got = _commits(st)
    peers_of(st).alive_refresh()
    assert _host(got) == [COUNTERS], [(c.kind, sorted(c.owners)) for c in got]


def test_the_month_merge_is_a_counters_commit(tmp_path):
    st, _ = host_stand(tmp_path)
    a = st.api.observed(make_probe(st.clock, rx=100, tx=200))
    got = _commits(st)
    assert st.api.month_merge(a.month, 1000, 2000) is True
    assert _host(got) and set(_host(got)) == {COUNTERS}, [(c.kind, sorted(c.owners)) for c in got]


def test_the_watch_is_woken_when_the_link_falls_and_rises_without_traffic(tmp_path):
    """Линк лёг и поднялся, а счётчики стоят: каждый такт будит сторожа канала — иначе он не увидит перехода."""
    st, _ = host_stand(tmp_path)
    sched = ManualSched("gw.channel", role="gateway", order=_order("gateway"))
    sched.add_all([Job(WATCH, OnDemand(), lambda: None, wake=("gw.host",))])
    st.kernel.on_commit(sched.committed)
    st.api.observed(make_probe(st.clock, rx=100, tx=200))
    sched.run_woken()
    for up in (False, True):
        st.clock.shift(minutes=3)
        st.api.observed(make_probe(st.clock, up=up, alive=up, rx=100, tx=200))
        assert sched.woken() == (WATCH,), f"такт с линком up={up} не разбудил {WATCH}"
        sched.run_woken()
