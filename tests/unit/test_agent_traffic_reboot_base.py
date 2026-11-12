"""Базы дельт опроса трафика после перезагрузки хоста: счётчики пиров
обнуляются, и базы прежней загрузки читаются как нулевые.

Цена ошибки: счётчик, успевший до первого опроса после загрузки перерасти
прежнюю базу, дал бы «новое − база» — месяц и предел недосчитаны на величину
базы; номер загрузки, не прочитанный или ещё не записанный, принятый за
перезагрузку, посчитал бы весь счётчик второй раз.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel import state
from awgbot.agent.traffic import _poll
from tests.trafficstand import Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "bot.db")
    yield s
    s.close()


def _month(st, device) -> tuple[int, int]:
    row = st.row(device)
    return row["traffic_rx_month"], row["traffic_tx_month"]


def _base(st, device):
    return st.rows("SELECT last_rx, last_tx FROM traffic_samples WHERE device_id = ?", (device,))


@pytest.mark.parametrize("after", [700, 1500])
def test_after_a_reboot_the_whole_counter_counts(st, after):
    p = st.profile()
    d = st.device(p)
    st.peer(d, 1000, 400)
    st.traffic.poll()
    st.host.boot = "boot-B"
    st.peer(d, after, 50)
    st.traffic.poll()
    assert _month(st, d) == (after, 50)
    assert st.state(_poll.BOOT) == "boot-B"
    st.peer(d, after + 10, 60)
    st.traffic.poll()
    assert _month(st, d) == (after + 10, 60)


def test_a_device_unseen_at_the_reboot_poll_gets_a_zero_base(st):
    """Интерфейс не прочитался на первом опросе после загрузки, или счётчики ещё нулевые:
    следующий опрос не сравнивает новый счётчик с базой прежней загрузки."""
    p = st.profile()
    gone, idle = st.device(p), st.device(p)
    st.peer(gone, 1000, 1000)
    st.peer(idle, 2000, 2000)
    st.traffic.poll()
    st.host.boot = "boot-B"
    del st.host.dump[st.devices.rows[gone].public_key]
    st.peer(idle, 0, 0)
    st.traffic.poll()
    assert _base(st, gone) == [(0, 0)] and _base(st, idle) == [(0, 0)]
    st.peer(gone, 1500, 1200)
    st.peer(idle, 2500, 2100)
    st.traffic.poll()
    assert _month(st, gone) == (1500, 1200)
    assert _month(st, idle) == (2500, 2100)


def test_the_first_poll_without_a_recorded_boot_keeps_the_difference(st):
    """Номер ещё не записан (первый опрос после обновления) — не перезагрузка."""
    p = st.profile()
    d = st.device(p)
    st.peer(d, 1000, 1000)
    st.traffic.poll()
    with st.db._kernel.tx():
        state.delete(st.db._kernel.conn(), _poll.BOOT)
    st.peer(d, 1600, 1100)
    st.traffic.poll()
    assert _month(st, d) == (600, 100)
    assert st.state(_poll.BOOT) == "boot-A"


def test_an_unread_boot_is_not_a_reboot_and_not_recorded(st):
    p = st.profile()
    d = st.device(p)
    st.peer(d, 1000, 1000)
    st.traffic.poll()
    st.host.boot = ""
    st.peer(d, 1600, 1100)
    st.traffic.poll()
    assert _month(st, d) == (600, 100)
    assert st.state(_poll.BOOT) == "boot-A"


def test_the_same_boot_writes_nothing_more(st):
    p = st.profile()
    d = st.device(p)
    st.peer(d, 1000, 1000)
    st.traffic.poll()
    before = st.db.commits
    st.tick(300)
    st.traffic.poll()
    assert _base(st, d) == [(1000, 1000)]
    assert st.db.commits - before <= 1, "опрос без изменений пишет больше прежнего"
