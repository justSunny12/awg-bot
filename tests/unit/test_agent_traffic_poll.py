"""Такт опроса модуля трафика агента с подставными портами: дельты с откатом
счётчика ядра, неизменные счётчики без записи, онлайн без зондов кворума,
отметки связи и первое рукопожатие в окне переезда, учёт через шлюзы по
поколению таблицы, отказ таблицы учёта, замок опроса уровня модуля.

Цена ошибки: откат счётчика, принятый за отрицательную дельту, теряет трафик
или уводит весь счётчик интерфейса в месяц дважды; запись на каждом такте при
неизменных счётчиках — запись на диск каждые пять минут на устройство; зонд в
онлайне — цифра панели больше на число голосующих; отказ таблицы учёта,
прочитанный как «счётчиков нет», обнуляет базы и даёт скачок; замок у
экземпляра — два агента над одной базой пишут дельты одного дампа дважды.
"""
from __future__ import annotations

import pytest

from awgbot.agent.traffic import _poll
from tests.trafficstand import GB, RfImage, Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "bot.db")
    yield s
    s.close()


def _samples(st, device):
    return st.rows("SELECT last_rx, last_tx, last_update FROM traffic_samples WHERE device_id = ?", (device,))


def test_the_first_poll_lays_the_base_and_the_next_adds_the_difference(st):
    p = st.profile()
    d = st.device(p)
    st.peer(d, 1000, 500)
    st.traffic.poll()
    assert (st.row(d)["traffic_rx_month"], st.row(d)["traffic_tx_month"]) == (0, 0)
    st.peer(d, 1600, 700)
    st.traffic.poll()
    row = st.row(d)
    assert (row["traffic_rx_month"], row["traffic_tx_month"]) == (600, 200)
    assert (row["traffic_rx_period"], row["traffic_tx_period"]) == (600, 200)
    assert st.journal.counts == [(d, 600, 200, 0, 0, None)]


def test_a_counter_that_fell_counts_its_whole_value(st):
    """Перезапуск awg: показание меньше базы — всё текущее значение — прирост."""
    p = st.profile()
    d = st.device(p)
    st.peer(d, 5000, 5000)
    st.traffic.poll()
    st.peer(d, 300, 5100)
    st.traffic.poll()
    row = st.row(d)
    assert (row["traffic_rx_month"], row["traffic_tx_month"]) == (300, 100)
    assert _samples(st, d)[0][:2] == (300, 5100)


def test_unchanged_counters_write_no_base_and_no_delta(st):
    p = st.profile()
    d = st.device(p)
    st.peer(d, 1000, 500)
    st.traffic.poll()
    before = _samples(st, d)
    st.tick(300)
    st.traffic.poll()
    assert _samples(st, d) == before, "база дельт переписана при тех же счётчиках"
    assert st.journal.counts == []


def test_online_counts_fresh_handshakes_without_the_quorum_probes(st):
    p = st.profile()
    a, b, c = st.device(p), st.device(p), st.device(p)
    now = int(st.at.timestamp())
    st.peer(a, 1, 1, hs=now - 10)
    st.peer(b, 1, 1, hs=now - 10, probe=True)
    st.peer(c, 1, 1, hs=now - 3600)
    assert st.traffic.poll().online == 1
    assert st.state("online_count") == "1"
    assert st.state("online_polled_at") == str(now)


def test_a_handshake_from_the_future_is_not_online(st):
    p = st.profile()
    d = st.device(p)
    st.peer(d, 1, 1, hs=int(st.at.timestamp()) + 100)
    assert st.traffic.poll().online == 0


def test_handshakes_are_written_only_when_they_change(st):
    p = st.profile()
    a, b = st.device(p), st.device(p)
    st.peer(a, 1, 1, hs=111)
    st.peer(b, 1, 1)                                     # без рукопожатия — пустым не затирается
    st.traffic.poll()
    assert st.devices.handshakes == [[(a, 111)]]
    st.traffic.poll()
    assert st.devices.handshakes == [[(a, 111)]], "то же рукопожатие записано второй раз"


def test_the_first_handshake_in_the_migration_window_is_drawn_and_reported(st):
    st.migration.on = True
    p = st.profile()
    old = st.device(p)
    twin = st.device(p, twin_of=old)
    st.peer(twin, 1, 1, hs=222)
    report = st.traffic.poll()
    assert report.first_seen == [twin]
    assert st.devices.handshakes == [], "первое рукопожатие в окне — жребием, не обычной записью"
    assert st.traffic.poll().first_seen == [], "поздравление — одно"


def test_outside_the_window_the_first_handshake_is_an_ordinary_write(st):
    p = st.profile()
    d = st.device(p)
    st.peer(d, 1, 1, hs=333)
    assert st.traffic.poll().first_seen == []
    assert st.devices.handshakes == [[(d, 333)]]


def test_a_peer_without_a_device_and_a_device_without_a_peer_are_skipped(st):
    from awgbot.agent.traffic.ops import Peer
    p = st.profile()
    d = st.device(p)
    st.host.dump["DUMMY-stranger"] = Peer(public_key="DUMMY-stranger", rx=9, tx=9, last_handshake=None, probe=False)
    st.traffic.poll()
    assert _samples(st, d) == []


# ── учёт через шлюзы ─────────────────────────────────────────────────────────

def _rf_on(st, *devices):
    st.links.links = ["awglink"]
    st.host.rf = RfImage(handle=40, counters={"rf_up": 0, "rf_dn": 0, **{f"d{x}_up": 0 for x in devices},
                                              **{f"d{x}_dn": 0 for x in devices}})


def test_the_first_generation_lays_the_base_and_the_same_one_adds_the_difference(st):
    p = st.profile()
    d = st.device(p)
    _rf_on(st, d)
    st.host.rf.counters.update({"rf_up": 100, "rf_dn": 50, f"d{d}_up": 100, f"d{d}_dn": 50})
    st.traffic.poll()
    assert (st.row(d)["rf_rx_month"], st.row(d)["rf_tx_month"]) == (0, 0), "поколения не было — только база"
    st.host.rf.counters.update({"rf_up": 400, "rf_dn": 80, f"d{d}_up": 300, f"d{d}_dn": 70})
    st.traffic.poll()
    assert (st.row(d)["rf_rx_month"], st.row(d)["rf_tx_month"]) == (200, 20)
    total = st.traffic.month_total()
    assert (total.rf_server.rx, total.rf_server.tx) == (300, 30)
    assert (total.rf_devices.rx, total.rf_devices.tx) == (200, 20)


def test_a_new_generation_counts_the_whole_value(st):
    """Перезагрузка хоста: другой номер загрузки — счётчики с нуля, всё текущее — прирост."""
    p = st.profile()
    d = st.device(p)
    _rf_on(st, d)
    st.host.rf.counters.update({f"d{d}_up": 1000, f"d{d}_dn": 1000})
    st.traffic.poll()
    st.host.boot = "boot-B"
    st.host.rf.counters.update({f"d{d}_up": 30, f"d{d}_dn": 40})
    st.traffic.poll()
    assert (st.row(d)["rf_rx_month"], st.row(d)["rf_tx_month"]) == (30, 40)
    assert st.state("rf_acct_gen") == "boot-B:40"


def test_a_device_without_counters_waits_for_the_table(st):
    p = st.profile()
    d = st.device(p)
    _rf_on(st)
    st.traffic.poll()
    assert st.rows("SELECT * FROM rf_samples WHERE device_id = ?", (d,)) == []


def test_an_unread_table_touches_no_base_and_is_not_set_up_blindly(st):
    """Не узнать — не «нет»: таблица не прочиталась — ни баз, ни постановки состава."""
    p = st.profile()
    d = st.device(p)
    _rf_on(st, d)
    st.host.rf.counters.update({f"d{d}_up": 100, f"d{d}_dn": 100})
    st.traffic.poll()
    bases = st.rows("SELECT last_up, last_dn FROM rf_samples")
    gen = st.state("rf_acct_gen")
    st.host.syncs.clear()
    st.host.rf_error = "core_busy"
    st.peer(d, 10, 10)
    st.traffic.poll()
    assert st.rows("SELECT last_up, last_dn FROM rf_samples") == bases
    assert st.state("rf_acct_gen") == gen
    assert st.host.syncs == []
    assert st.traffic.rf_shown().error == "core_busy"
    assert _samples(st, d), "обычное потребление копится и при отказе учёта"


def test_the_table_is_set_up_after_the_commit_with_the_devices_and_the_pair(st):
    p = st.profile()
    d = st.device(p)
    gw = st.device(p, gateway=True)
    _rf_on(st, d)
    st.links.peer4 = "198.51.100.2"
    st.traffic.poll()
    (state, links, devices, peer4), = st.host.syncs
    assert links == ["awglink"] and peer4 == "198.51.100.2"
    assert [x for x, _ in devices] == [d] and gw not in [x for x, _ in devices]
    assert state is st.host.rf


def test_without_links_there_is_no_accounting_and_the_old_error_goes(st):
    p = st.profile()
    st.device(p)
    _rf_on(st)
    st.host.sync_error = "nft_refused"
    st.traffic.poll()
    assert st.traffic.rf_shown().error == "nft_refused"
    st.links.links = []
    st.traffic.poll()
    assert st.traffic.rf_shown().error == ""
    assert len(st.host.syncs) == 1


def test_the_rf_line_is_visible_while_the_month_has_traffic(st):
    st.links.on = False
    assert st.traffic.rf_shown().visible is False
    st.db.set_state("rf_month_rx", str(GB))
    shown = st.traffic.rf_shown()
    assert shown.visible is True and shown.enabled is False
    st.links.on = True
    assert st.traffic.rf_shown().enabled is True


# ── замок опроса ─────────────────────────────────────────────────────────────

def test_the_poll_lock_is_held_during_the_dump_and_is_one_for_every_module(st):
    """Два модуля над одной базой: дамп каждого — под одним замком уровня модуля."""
    other = st.module()
    held = []
    st.host.inside = lambda: held.append(not _poll._POLL_LOCK.acquire(blocking=False))
    st.traffic.poll()
    other.poll()
    assert held == [True, True]
    assert not _poll._POLL_LOCK.locked()


def test_a_failed_poll_releases_the_lock(st):
    def boom():
        raise RuntimeError("DUMMY")
    st.host.inside = boom
    with pytest.raises(RuntimeError):
        st.traffic.poll()
    assert not _poll._POLL_LOCK.locked()
