"""Отказ службы хоста чтению интерфейсов помнится: список, карточка, опрос трафика и сверка не ждут срок
чтения каждый раз.

Цена ошибки: зависшая служба хоста стоит каждому чтению устройств срок чтения на каждый интерфейс; либо
память отказа держит интерфейс без порта и после того, как служба хоста ожила, или отдаёт её конфигу.
"""
from __future__ import annotations

from awgbot.agent.peers.lanes import REFUSED_S

from . import _make
from ._make import MAIN


def _reads(ports) -> int:
    return len(ports.scene.calls("iface.params"))


def test_a_refused_read_is_asked_once_until_the_memory_ends(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.refuse("iface.params")
    first = st.api.ifaces()
    st.api.ifaces()
    st.api.ifaces()
    assert _reads(ports) == 1, "отказ не запомнен: каждое чтение снова ждёт службу хоста"
    assert first[0].name == MAIN and first[0].port is None
    ports.scene.allow("iface.params")
    st.clock.shift(seconds=REFUSED_S - 1)
    assert st.api.ifaces()[0].port is None and _reads(ports) == 1
    st.clock.shift(seconds=1)
    got = st.api.ifaces()[0]
    assert _reads(ports) == 2, "память отказа не истекает"
    assert (got.port, got.subnet) == (51820, "10.8.1.0/24"), "ожившая служба хоста не прочитана"


def test_params_ask_the_host_even_while_a_refusal_is_remembered(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.refuse("iface.params")
    st.api.ifaces()
    ports.scene.allow("iface.params")
    assert st.api.params(MAIN).port == 51820, "параметры конфига отдали память отказа"
    assert _reads(ports) == 2
    assert st.api.ifaces()[0].port == 51820, "удачное чтение не сняло память отказа"
    assert _reads(ports) == 2
