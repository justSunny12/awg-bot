"""Модуль устройств агента: причины профиля у нового устройства с первой
записи, причины переведённого — у модуля блокировок, база дельты трафика
пересозданного пира — с нуля.

Цена ошибки: устройство закрытого профиля, рождённое с пустой маской, при
падении процесса до наследования работает насовсем; адрес, закрытый после
пира, — окно открытого доступа; осиротевшая блокировка после отказа пира
закрывает будущего владельца адреса; база прежнего пира после смены ключей
съедает объём нового на свою величину.
"""
from __future__ import annotations

import pytest

from awgbot.agent.blocks.model import mask_of
from awgbot.agent.devices.model import CORE
from awgbot.proto.errors import ApiError
from tests.devicesstand import DevicesStand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    stand = DevicesStand(tmp_path / "devices.db")
    yield stand
    stand.close()


def _mask(st, device: int) -> int:
    row = st.store.get(device)
    assert row is not None
    return int(row["block_reason"])


def test_a_closed_profile_device_is_written_with_the_reasons_and_closed_before_the_peer(st):
    vera = st.user(500)
    st.blocks.owes[vera] = ["expiry", "admin_silent"]
    dev = st.devices.add(vera, "Телефон")
    assert _mask(st, dev.id) == mask_of(["expiry", "admin_silent"])
    kinds = [c[0] for c in st.calls]
    assert kinds.index("rows.new") < kinds.index("block") < kinds.index("peer_add")
    assert ("block", dev.address, True) in st.calls, "адрес закрыт вне замка правок"
    assert st.blocks.inherited == [dev.id], "наследование после записи — для причин, появившихся позже"


def test_an_open_profile_device_is_not_blocked_at_all(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    assert _mask(st, dev.id) == 0
    assert st.host.blocked == []


def test_a_refused_peer_takes_the_record_and_the_block_back(st):
    vera = st.user(500)
    st.blocks.owes[vera] = ["paused"]
    st.host.refuse_add = {"DUMMY-pub-1"}
    with pytest.raises(ApiError) as e:
        st.devices.add(vera, "Телефон")
    assert e.value.data.get("why") == CORE
    assert st.rows_of("SELECT id FROM devices WHERE client_id = ?", (vera,)) == []
    assert st.host.blocked == st.host.unblocked != []


def test_rekey_lays_a_zero_base_for_each_new_peer_with_its_keys(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.migration.window = True
    twin = st.migration.twin(dev.id)
    st.devices.rekey(dev.id)
    assert sorted(st.rows.rebased) == sorted([dev.id, twin])


def test_keys_given_back_after_a_refusal_lay_a_zero_base_too(st):
    """Прежний ключ ставится в ядро заново — и его счётчики с нуля."""
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.migration.window = True
    twin = st.migration.twin(dev.id)
    st.host.refuse_remove = {st.key_of(twin)}
    with pytest.raises(ApiError):
        st.devices.rekey(dev.id)
    assert st.rows.rebased == [dev.id, dev.id]


def test_the_move_hands_the_donor_reasons_to_the_blocks(st):
    vera, lev = st.user(500), st.user(700, "Лев")
    dev = st.devices.add(vera, "Телефон")
    st.users.mask_put(vera, ["admin_notified"], [])
    st.devices.move(dev.id, lev)
    assert st.blocks.moved == [(dev.id, ["admin_notified"])]


def test_a_failed_move_does_not_touch_the_reasons(st):
    vera, lev = st.user(500), st.user(700, "Лев", limit=1)
    st.devices.add(lev, "своё")
    dev = st.devices.add(vera, "Телефон")
    with pytest.raises(ApiError):
        st.devices.move(dev.id, lev)
    assert st.blocks.moved == []
