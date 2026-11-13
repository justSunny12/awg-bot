"""Новое устройство администратора: доводку (SSH к хосту из туннеля и записи резолвера
администратора) делает сама операция `devices.add` — портом сборки, сразу после записи и пира.

- устройство профиля администратора — порт зовётся один раз, в окне переезда тоже один раз
  (устройство одно, хоть записей две);
- устройство пользователя и служебного профиля — не зовётся;
- отказ добавления (мест нет, ядро не приняло пир) — не зовётся: устройства нет;
- сборка без порта (умолчание) — добавление работает, доводки нет.

Цена ошибки: доводка вне операции — устройство администратора, добавленное из чата над агентом,
ждёт SSH к хосту до ближайшего такта; доводка дважды или на чужом устройстве — лишние правки
файервола и резолвера; доводка на отказе — правка под устройство, которого нет.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.devices.ops import Devices
from awgbot.proto.errors import ApiError
from tests.devicesstand import DevicesStand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    stand = DevicesStand(tmp_path / "devices.db")
    yield stand
    stand.close()


@pytest.fixture
def heard(st):
    """Модуль устройств стенда с портом доводки, который записывает вызовы."""
    calls: list[str] = []
    st.devices = Devices(st.kernel, clock=st.clock, identity=st.ident, users=st.users, blocks=st.blocks,
                         ports=replace(st.ports, admin_added=lambda: calls.append("admin_added")),
                         actor=lambda: st.actor)
    return calls


def test_an_admin_device_runs_the_admin_follow_up_once(st, heard):
    dev = st.devices.add(st.admin_profile, "iPhone")
    assert heard == ["admin_added"]
    assert st.devices.get(dev.id).name == "iPhone"


def test_in_the_migration_window_the_follow_up_runs_once_for_the_pair(st, heard):
    st.migration.window = True
    st.devices.add(st.admin_profile, "iPad")
    assert heard == ["admin_added"]


def test_user_and_service_devices_run_no_follow_up(st, heard):
    vera = st.user(500)
    st.devices.add(vera, "Телефон")
    st.devices.add(st.users.service(), "чужой пир")
    assert heard == []


def test_a_refused_add_runs_no_follow_up(st, heard):
    with st.kernel.tx():
        st.kernel.conn().execute("UPDATE clients SET device_limit = 1 WHERE id = ?", (st.admin_profile,))
    st.devices.add(st.admin_profile, "первое")
    heard.clear()
    with pytest.raises(ApiError):
        st.devices.add(st.admin_profile, "второе")
    st.host.refuse_add.add(f"DUMMY-pub-{st.host.n + 1}")     # ядро не примет следующий пир
    with st.kernel.tx():
        st.kernel.conn().execute("UPDATE clients SET device_limit = 0 WHERE id = ?", (st.admin_profile,))
    with pytest.raises(ApiError):
        st.devices.add(st.admin_profile, "третье")
    assert heard == []


def test_without_the_port_the_add_works_as_before(st):
    dev = st.devices.add(st.admin_profile, "Ноутбук")
    assert st.devices.get(dev.id).profile == st.admin_profile
