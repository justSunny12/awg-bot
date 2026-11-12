"""Причины блокировки устройства, переведённого другому владельцу, и причины, с
которыми рождается новое устройство профиля (модуль блокировок).

Цена ошибки: переведённое устройство живёт по подписке прежнего владельца —
закрыто у человека с живой подпиской (снять нечем: ручная разблокировка
следствий подписки не снимает) или открыто у истёкшего, приостановленного,
закрытого администратором; собственная блокировка устройства, снятая
переводом, — обход закрытия; доступ, открытый на миг между снятием прежних и
постановкой новых причин, — подаренная сессия.
"""
from __future__ import annotations

import pytest

from tests.blocksstand import BlocksStand, Dev

pytestmark = pytest.mark.unit

ADDR = "10.8.1.40"


@pytest.fixture
def st(tmp_path):
    stand = BlocksStand(tmp_path / "blocks.db")
    yield stand
    stand.close()


def _move(st, device: int, to: int) -> None:
    """Что делает перевод с записью: владелец — другой (пара — тоже)."""
    for d in [device] + ([st.devices.rows[device].twin] if st.devices.rows[device].twin else []):
        st.devices.rows[d].owner = to


def _closed(st, device: int, *reasons: str) -> None:
    st.devices.rows[device].mask = 0
    st.devices.mask_put(device, list(reasons), [])
    st.gate.closed.add(st.devices.address(device))


def test_reasons_of_an_expired_owner_leave_with_the_move_to_a_live_one(st):
    _closed(st, 40, "expiry", "paused", "traffic_profile")
    _move(st, 40, st.stranger)
    assert st.blocks.device_moved(40, ["expiry", "paused", "traffic_profile"]) == []
    assert ADDR not in st.gate.closed


@pytest.mark.parametrize("how", ["expired", "paused", "traffic_profile", "admin_silent", "admin_notified"])
def test_an_open_device_moved_to_a_closed_owner_closes(st, how):
    if how == "expired":
        st.standing.expired.add(st.stranger)
    elif how == "paused":
        st.standing.paused.add(st.stranger)
    else:
        st.users.mask_put(st.stranger, [how], [])
    _move(st, 40, st.stranger)
    want = {"expired": "expiry", "paused": "paused"}.get(how, how)
    assert st.blocks.device_moved(40, []) == [want]
    assert ADDR in st.gate.closed


def test_own_reasons_of_the_device_stay(st):
    """Предел самого устройства, закрытие пользователем и ручная причина, которой
    нет у профиля прежнего владельца, — причины устройства, а не владельца."""
    _closed(st, 40, "traffic_device", "user", "admin_notified", "expiry")
    _move(st, 40, st.stranger)
    assert st.blocks.device_moved(40, []) == ["traffic_device", "admin_notified", "user"]
    assert ADDR in st.gate.closed


def test_a_manual_reason_of_the_donor_profile_leaves(st):
    _closed(st, 40, "admin_silent")
    _move(st, 40, st.stranger)
    assert st.blocks.device_moved(40, ["admin_silent"]) == []
    assert ADDR not in st.gate.closed


def test_closed_to_closed_never_opens_the_address(st):
    """Сначала ставятся причины нового владельца, потом снимаются прежние."""
    _closed(st, 40, "expiry")
    st.standing.paused.add(st.stranger)
    _move(st, 40, st.stranger)
    assert st.blocks.device_moved(40, []) == ["paused"]
    assert ("open", ADDR) not in st.gate.calls
    assert ADDR in st.gate.closed


def test_the_same_reason_at_both_owners_stays_without_a_write(st):
    _closed(st, 40, "expiry")
    st.standing.expired.add(st.stranger)
    _move(st, 40, st.stranger)
    writes = len(st.devices.writes)
    assert st.blocks.device_moved(40, []) == ["expiry"]
    assert len(st.devices.writes) == writes


def test_the_pair_of_the_migration_window_follows_together(st):
    _closed(st, 41, "expiry")
    _closed(st, 141, "expiry")
    st.standing.paused.add(st.stranger)
    _move(st, 41, st.stranger)
    st.blocks.device_moved(41, [])
    assert st.mask(41) == ["paused"] and st.mask(141) == ["paused"]
    assert {"10.8.1.41", "10.8.1.141"} <= st.gate.closed


def test_moved_to_the_service_profile_or_missing_changes_nothing(st):
    _closed(st, 40, "expiry")
    _move(st, 40, st.users.service())
    assert st.blocks.device_moved(40, ["expiry"]) == ["expiry"]
    assert st.blocks.device_moved(999, []) == []


def test_owed_is_what_a_new_device_inherits(st):
    assert st.blocks.owed(st.owner) == []
    st.standing.expired.add(st.owner)
    st.standing.paused.add(st.owner)
    st.users.mask_put(st.owner, ["admin_silent", "traffic_profile"], [])
    owed = st.blocks.owed(st.owner)
    assert sorted(owed) == ["admin_silent", "expiry", "paused", "traffic_profile"]
    st.devices.rows[70] = Dev(st.owner)
    assert sorted(st.blocks.device_inherit(70)) == sorted(owed)
    assert st.blocks.owed(st.users.service()) == []
    assert st.blocks.owed(999) == []
