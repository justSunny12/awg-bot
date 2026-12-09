"""Память отказа службы хоста у параметров интерфейса: отказ по сроку (`timeout`) помнится не дольше срока
одного чтения от момента, когда пришёл, и отдаётся тем же отказом; прочие отказы (`busy`, обрыв и пропажа службы
хоста — их пережидает транспорт, предметные) не помнятся; `forget` его стирает.

Цена ошибки: при зависшей службе хоста каждое из десятков обращений шага ждёт срок заново — минуты занятого
потока; память дольше срока — ожившая служба хоста минутами «не отвечает», а мягкое чтение отдаёт подсеть из
настроек вместо настоящей.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers import model as peers_model
from awgbot.agent.peers._host.core import Core
from awgbot.agent.peers.lanes import Lane, Lanes
from awgbot.common import timeouts
from awgbot.proto.errors import ApiError

from . import _make
from ._make import MAIN

LANE = Lane(MAIN, "main", "10.8.1")
SETTINGS_NET = "10.8.0.0/16"            # шире подсети строк `Address` (10.8.1.0/24): видно, откуда взята


def _lanes(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    # память параметров не читает строк полос: хранилище ей не нужно
    lanes = Lanes(store=None, host=Core(ports.scene.host), conf=st.base.conf, clock=st.base.clock)  # type: ignore[arg-type]
    return st, ports, lanes


def _asked(ports) -> int:
    return len(ports.scene.host.calls_of("iface.params"))


def _strict(lanes):
    with pytest.raises(HostRefused) as caught:
        lanes.iface_strict(LANE)
    return caught.value.refusal


def test_a_silent_host_service_is_asked_once_for_many_reads_within_the_term(tmp_path, caplog):
    st, ports = _make.peers_stand(tmp_path, settings={peers_model.SUBNET_CIDR.key: SETTINGS_NET})
    ports.scene.refuse("iface.params", "timeout", "")
    soft = []
    with caplog.at_level(logging.INFO, logger="awgbot.agent.peers"):
        for i in range(25):
            if i % 3 == 0:
                soft.append(st.api.ifaces()[0])
            else:
                with pytest.raises((ApiError, HostRefused)):  # строгое чтение и параметры — отказом
                    (st.api.ifaces_strict if i % 3 == 1 else lambda: st.api.params(MAIN))()
    assert _asked(ports) == 1, "отказ без ответа не запомнен: служба хоста спрошена на каждое обращение"
    assert all(i.port is None and str(i.subnet) == SETTINGS_NET for i in soft), \
        f"мягкая строка — не подсеть из настроек: {soft}"
    said = [r for r in caplog.records if r.module == "lanes" and r.funcName == "iface"]
    assert len(said) == 1, "строка о непрочитанных параметрах — не одна до первого удачного чтения"


def test_the_strict_reads_get_the_same_refusal(tmp_path):
    st, ports, lanes = _lanes(tmp_path)
    ports.scene.refuse("iface.params", "timeout", "")
    first, second = _strict(lanes), _strict(lanes)
    assert (second.op, second.code, second.why, second.detail) == (first.op, first.code, first.why, first.detail)
    assert first.code == "timeout"
    assert _asked(ports) == 1


def test_a_refusal_by_the_term_is_remembered(tmp_path):
    st, ports, lanes = _lanes(tmp_path)
    ports.scene.refuse("iface.params", "timeout", "")
    _strict(lanes)
    _strict(lanes)
    assert _asked(ports) == 1


def test_the_mark_is_set_when_the_refusal_came_not_when_the_call_left(tmp_path):
    st, ports, lanes = _lanes(tmp_path)
    host = ports.scene.host

    def hung(**_args):
        st.clock.shift(seconds=timeouts.LOCAL_READ)
        raise _make.refused("iface.params", "timeout")
    host.reset("iface.params")
    host.answer_with("iface.params", hung)
    _strict(lanes)
    _strict(lanes)
    assert _asked(ports) == 1, "отметка отказа взята до вызова и истекла в миг возврата"


def test_after_one_read_term_the_host_service_is_asked_again_and_its_answer_is_kept(tmp_path):
    st, ports, lanes = _lanes(tmp_path)
    ports.scene.refuse("iface.params", "timeout", "")
    _strict(lanes)
    st.clock.shift(seconds=timeouts.LOCAL_READ - 1)
    _strict(lanes)
    assert _asked(ports) == 1
    st.clock.shift(seconds=1)
    ports.scene.allow("iface.params")
    assert lanes.iface_strict(LANE).port == 51820
    assert _asked(ports) == 2, "отказ помнится дольше срока одного чтения"
    lanes.iface_strict(LANE)
    assert _asked(ports) == 2, "удачное чтение не запомнено обычной памятью"


@pytest.mark.parametrize("code, why", [("busy", "lock"), ("unavailable", "absent"), ("unavailable", "io"),
                                       ("unavailable", "closed"), ("failed", "read")])
def test_an_instant_refusal_is_not_remembered(tmp_path, code, why):
    st, ports, lanes = _lanes(tmp_path)
    ports.scene.refuse("iface.params", code, why)
    _strict(lanes)
    _strict(lanes)
    assert _asked(ports) == 2, f"мгновенный отказ {code}{{{why}}} запомнен"


@pytest.mark.parametrize("which", [MAIN, None])
def test_forget_drops_the_remembered_refusal(tmp_path, which):
    st, ports, lanes = _lanes(tmp_path)
    ports.scene.refuse("iface.params", "timeout", "")
    _strict(lanes)
    ports.scene.allow("iface.params")
    lanes.forget(which)
    assert lanes.iface_strict(LANE).port == 51820, "после forget отдан запомненный отказ"
    assert _asked(ports) == 2
