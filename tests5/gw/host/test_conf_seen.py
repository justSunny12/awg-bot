"""Побудка сторожа канала коммитом `gw.host`: только при смене того, что он читает, — штампа и отпечатка стоящего
конфига линка и порта канала в строках юнита; счётчики и момент такта читателям видны по-прежнему.

Цена ошибки: побудка каждым тактом — лишняя запись и ход к службе хоста за строками юнита раз в такт монитора; нет
побудки при смене — сессия канала висит на прежнем порту, клиент не гаснет при снятом конфиге линка и не поднимается
при вернувшемся; счётчики пропали из фактов — панель и `peers.alive` без трафика и момента замера.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.gw.host.model import Env, Probe
from awgbot.agent.gw.host.store import Store
from awgbot.agent.kernel.db import COUNTERS, DATA, Commit
from awgbot.agent.kernel.sched import Job, OnDemand
from tests5.kit.sched import ManualSched
from tests5.kit.stand import _order

from ._make import CHANNEL_PORT, host_stand, make_probe, restart

WATCH = "gw.channel.watch"
PRINT_A = "a" * 16
PRINT_B = "b" * 16


def _watch(st) -> ManualSched:
    sched = ManualSched("gw.channel", role="gateway", order=_order("gateway"))
    sched.add_all([Job(WATCH, OnDemand(), lambda: None, wake=("gw.host",))])
    st.kernel.on_commit(sched.committed)
    return sched


def _env(port: int | None) -> Env:
    return Env(client_subnet=None, link_if=None, admin_ips=(), lan_mode=False, lan_subnets=(), peer_lan_nets=(),
               resolver=None, channel_port=port)  # type: ignore[arg-type]


def _probe(st, *, rx: int = 0, contract: str | None = "1", link_print: str | None = PRINT_A,
           port: int | None = CHANNEL_PORT, env: bool = True) -> Probe:
    p = make_probe(st.clock, rx=rx, tx=rx)
    return replace(p, plumbing=replace(p.plumbing, contract=contract, link_print=link_print),
                   env=_env(port) if env else None)


def _observed(st, probe: Probe) -> None:
    """Такт так, как его ведёт монитор: живой обход (отметка замка применения на его начало), затем запись — иначе
    отпечатки обхода не пишутся (см. `facts.py`)."""
    st.api.probe()
    st.api.observed(probe)


def _woken_by(st, sched: ManualSched, probe: Probe) -> bool:
    st.clock.shift(minutes=1)
    _observed(st, probe)
    woken = sched.woken() == (WATCH,)
    sched.run_woken()
    return woken


def test_the_first_tick_wakes_the_watch(tmp_path):
    st, _ = host_stand(tmp_path)
    sched = _watch(st)
    assert _woken_by(st, sched, _probe(st))


def test_ticks_with_moving_counters_and_the_same_config_do_not_write_data(tmp_path):
    st, _ = host_stand(tmp_path)
    sched = _watch(st)
    _woken_by(st, sched, _probe(st))
    got: list[Commit] = []
    st.kernel.on_commit(got.append)
    for n in range(1, 6):
        assert not _woken_by(st, sched, _probe(st, rx=100 * n)), f"такт {n} без перемен разбудил {WATCH}"
    kinds = {c.kind for c in got if "gw.host" in c.owners}
    assert kinds == {COUNTERS}, kinds


def test_a_new_contract_stamp_wakes_the_watch(tmp_path):
    st, _ = host_stand(tmp_path)
    sched = _watch(st)
    _woken_by(st, sched, _probe(st))
    assert _woken_by(st, sched, _probe(st, contract="2"))


def test_a_new_link_print_wakes_the_watch(tmp_path):
    st, _ = host_stand(tmp_path)
    sched = _watch(st)
    _woken_by(st, sched, _probe(st))
    assert _woken_by(st, sched, _probe(st, link_print=PRINT_B))


def test_a_gone_and_a_returned_link_config_wake_the_watch(tmp_path):
    st, _ = host_stand(tmp_path)
    sched = _watch(st)
    _woken_by(st, sched, _probe(st))
    assert _woken_by(st, sched, _probe(st, contract="", link_print=""))
    assert not _woken_by(st, sched, _probe(st, contract="", link_print="", rx=5))
    assert _woken_by(st, sched, _probe(st))


def test_an_unread_link_config_after_a_read_one_wakes_the_watch(tmp_path):
    """«Не узнать» после прочитанного — тоже смена читаемого: сторож сам решает, что «не узнать» ≠ «нет»."""
    st, _ = host_stand(tmp_path)
    sched = _watch(st)
    _woken_by(st, sched, _probe(st))
    assert _woken_by(st, sched, _probe(st, contract=None, link_print=None))


def test_a_new_channel_port_in_the_unit_wakes_the_watch(tmp_path):
    st, scene = host_stand(tmp_path)
    sched = _watch(st)
    first = st.api.probe()
    assert first.env is not None and first.env.channel_port == CHANNEL_PORT
    _woken_by(st, sched, first)
    assert not _woken_by(st, sched, st.api.probe()), "тот же порт разбудил сторожа"
    scene.env = replace(scene.env, link_channel_port=CHANNEL_PORT + 1)
    assert _woken_by(st, sched, st.api.probe()), "сменившийся порт канала сторожа не разбудил"


def test_unread_unit_lines_keep_the_port_they_do_not_change_it(tmp_path):
    st, _ = host_stand(tmp_path)
    sched = _watch(st)
    _woken_by(st, sched, _probe(st))
    assert not _woken_by(st, sched, _probe(st, env=False, rx=10)), "непрочитанные строки юнита — не смена порта"
    assert not _woken_by(st, sched, _probe(st, rx=20)), "прежний порт после непрочитанных строк — не смена"
    assert _woken_by(st, sched, _probe(st, port=None, rx=30)), "порт сняли из юнита — смена"


def test_a_transaction_changing_the_link_print_wakes_the_watch(tmp_path):
    st, _ = host_stand(tmp_path)
    sched = _watch(st)
    _woken_by(st, sched, _probe(st))
    store = Store(st.kernel)
    got: list[Commit] = []
    st.kernel.on_commit(got.append)
    store.seen_change(lambda s: replace(s, plumbing=replace(s.plumbing, link_print=PRINT_B)))
    assert sched.woken() == (WATCH,)
    assert [c.kind for c in got if "gw.host" in c.owners] == [DATA]
    sched.run_woken()
    store.seen_change(lambda s: s)
    assert sched.woken() == (), "правка без смены отпечатка разбудила сторожа"
    # порт канала правка не знает — остаётся прежним, следующий такт с тем же портом не будит
    assert not _woken_by(st, sched, _probe(st, link_print=PRINT_B))


def test_readers_see_the_counters_and_the_moment_of_the_last_tick(tmp_path):
    st, scene = host_stand(tmp_path)
    _observed(st, _probe(st, rx=100))
    st.clock.shift(minutes=1)
    _observed(st, _probe(st, rx=300))
    for api in (st.api, restart(st, scene).api):
        link = api.link()
        assert (int(link.rx), int(link.tx), link.at) == (300, 300, st.clock.moment())
        assert (int(link.month_rx), int(link.month_tx)) == (300, 300)
        assert api.plumbing().link_print == PRINT_A
