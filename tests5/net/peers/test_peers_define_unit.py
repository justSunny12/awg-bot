"""Заведение окна при уже бывшем конфиге: строка интерфейса пишется только поднятому интерфейсу.

Цена ошибки: подъём, оборванный между записью конфига и подъёмом юнита, становится окном переезда с неподнятым
интерфейсом — двойники рождаются на интерфейсе, которого в ядре нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.peers import model as peers_model
from awgbot.core.iface.model import Defined
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from awgbot.core.unit.model import UnitState
from tests5.kit import refused

from . import _make
from ._make import MAIN, MOVING

JOB = "0123456789abcdef"


def _two(tmp_path, how="exists"):
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), _make.moving_box())
    host = ports.scene.host
    host.answer("iface.define", Started(job=JOB))
    host.answer("job.wait", Job(id=JOB, kind="ifdefine", ran=Ran(end="ok", how=how)))
    host.answer("iface.define_result", Defined(created=how == "created", port=51821))
    return st, host


def _unit(host, active, file_state="enabled"):
    host.reset("unit.iface_state").answer("unit.iface_state", UnitState(active=active, file_state=file_state,
                                                                        result="success"))


@pytest.mark.parametrize("active, file_state", [("activating", "enabled"), ("inactive", "enabled"),
                                                ("failed", "enabled")])
def test_an_existing_conf_without_a_live_unit_is_down_and_no_row(tmp_path, active, file_state):
    st, host = _two(tmp_path)
    _unit(host, active, file_state)
    e = refused(st.api.iface_define, MOVING, "10.8.2", None)
    assert (e.name, e.data.get("why"), e.data.get("active")) == ("failed", peers_model.DOWN, active)
    assert [i.name for i in st.api.ifaces()] == [MAIN], "неподнятый интерфейс записан окном"


@pytest.mark.parametrize("file_state", ["enabled", "enabled-runtime", "disabled", ""])
def test_an_existing_conf_with_a_live_unit_is_the_window(tmp_path, file_state):
    """Поднят — значит активен: включённость (и незнакомое слово о ней, отданное пустым) окна не отменяет."""
    st, host = _two(tmp_path)
    _unit(host, "active", file_state)
    assert st.api.iface_define(MOVING, "10.8.2", None).created is False
    assert [i.name for i in st.api.ifaces()] == [MAIN, MOVING]


def test_an_existing_conf_with_a_silent_systemd_is_a_host_refusal(tmp_path):
    st, host = _two(tmp_path)
    _unit(host, "", "")
    e = refused(st.api.iface_define, MOVING, "10.8.2", None)
    assert (e.name, e.data.get("op"), e.data.get("code")) == ("unavailable", "unit.iface_state", "unavailable")
    assert [i.name for i in st.api.ifaces()] == [MAIN]


def test_a_created_interface_does_not_ask_the_unit(tmp_path):
    st, host = _two(tmp_path, "created")
    st.api.iface_define(MOVING, "10.8.2", 51821)
    assert "unit.iface_state" not in host.ops()


@pytest.mark.parametrize("how", ["created", "exists"])
def test_the_window_port_is_the_job_result_even_when_params_are_not_read(tmp_path, how):
    st, host = _two(tmp_path, how)
    _unit(host, "active")
    host.reset("iface.define_result").answer("iface.define_result", Defined(created=how == "created", port=51999))
    host.reset("iface.params").refuse("iface.params", "unavailable", why="absent")
    got = st.api.iface_define(MOVING, "10.8.2", None)
    assert (got.iface.name, got.iface.port) == (MOVING, 51999)


def test_retire_of_a_name_without_a_row_goes_to_the_host(tmp_path):
    st, host = _two(tmp_path)
    host.answer("iface.retire", True)
    assert st.api.iface_retire(MOVING) is True
    assert host.calls_of("iface.retire") == [{"iface": MOVING}]
