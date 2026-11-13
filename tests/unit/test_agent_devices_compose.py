"""Составные действия модуля устройств: устройство с местом под него (`add(…, add_slot=True)`) и
устройство для передачи (`add_handover`: имя, предел трафика, код передачи).

- место добавляется, только когда мест нет: предел становится равным занятому вместе с новым
  устройством; свободное место и «без предела» предел не трогают; место пишется после того, как
  пир встал, тем же словом владельцу, что о смене числа мест, но без кнопки подписки;
- место добавляет администратор и свой процесс; владельцу — `denied{role}` до любой записи;
- место не записалось — устройство убирается (пир, запись — без архива), предел прежний;
- устройство для передачи — по порядку «устройство, предел, код»; без предела модуль трафика не
  зовётся; отказ предела или кода убирает устройство без архива, вместе с двойником окна переезда и
  блокировкой адреса закрытого профиля; откат, который не вышел, — строка журнала, наверх идёт
  отказ шага.

Цена ошибки: место без устройства или устройство сверх предела; устройство, которое занимает
место, а кода передачи у человека нет; владелец, добавивший себе место сам; пир, оставшийся в
ядре после отката.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import ROLE, Who
from awgbot.agent.devices.model import CORE, NO_PROFILE, NO_SEAT
from awgbot.agent.devices.ops import Devices
from awgbot.proto.errors import ApiError
from tests.devicesstand import DevicesStand

pytestmark = pytest.mark.unit

GB = 1 << 30


@pytest.fixture
def st(tmp_path):
    stand = DevicesStand(tmp_path / "devices.db")
    yield stand
    stand.close()


def _limit(st, profile: int) -> int:
    return int(st.users.get(profile).device_limit)


def _devices(st, profile: int) -> list[str]:
    return [str(r[0]) for r in st.rows_of("SELECT name FROM devices WHERE client_id = ? ORDER BY id", (profile,))]


def _watch_limit(st, monkeypatch) -> list[tuple[int, int, bool, bool, int]]:
    """Записи предела мест: (профиль, предел, notify, plain, сколько пиров стояло в ядре)."""
    seen: list[tuple[int, int, bool, bool, int]] = []
    real = st.users.limit_put

    def put(profile, device_limit, notify=False, plain=False):
        seen.append((profile, device_limit, notify, plain, len(st.host.peers)))
        return real(profile, device_limit, notify, plain)
    monkeypatch.setattr(st.users, "limit_put", put)
    return seen


def _as_owner(st, profile: int, subject: int) -> Devices:
    """Модуль устройств с модулем прав: действует владелец профиля."""
    who = Who(actor=f"telegram:{subject}", participant=None, roles=["user"], profile=profile, holder=None, held=[],
              name="")
    return Devices(st.kernel, clock=st.clock, identity=st.ident, users=st.users, blocks=st.blocks, ports=st.ports,
                   actor=lambda: f"telegram:{subject}", who=lambda: who, limit=st.traffic.limit_device_put)


# ── устройство с местом ──────────────────────────────────────────────────────

def test_a_full_profile_gets_the_seat_with_the_device_after_the_peer_stands(st, monkeypatch):
    vera = st.user(500, limit=1)
    st.devices.add(vera, "первое")
    seen = _watch_limit(st, monkeypatch)
    got = st.devices.add(vera, "второе", notify=True, add_slot=True)
    assert _devices(st, vera) == ["первое", "второе"] and _limit(st, vera) == 2
    # слово о месте — запись модуля профилей: с `notify` и без кнопки подписки; пир уже стоял
    assert seen == [(vera, 2, True, True, 2)]
    assert st.key_of(got.id) in st.host.peers


def test_the_seat_is_the_taken_count_with_the_new_device_even_over_the_limit(st, monkeypatch):
    vera = st.user(500, limit=3)
    for name in ("а", "б", "в"):
        st.devices.add(vera, name)
    st.users.limit_put(vera, 1)                              # предел понизили ниже занятого: 3 из 1
    st.devices.add(vera, "г", add_slot=True)
    assert _limit(st, vera) == 4


@pytest.mark.parametrize("limit", [3, 0])
def test_a_free_seat_and_no_limit_leave_the_limit_alone(st, monkeypatch, limit):
    vera = st.user(500, limit=limit)
    st.devices.add(vera, "первое")
    seen = _watch_limit(st, monkeypatch)
    st.devices.add(vera, "второе", notify=True, add_slot=True)
    assert seen == [] and _limit(st, vera) == limit and _devices(st, vera) == ["первое", "второе"]


def test_without_add_slot_a_full_profile_is_refused_as_before(st):
    vera = st.user(500, limit=1)
    st.devices.add(vera, "первое")
    with pytest.raises(ApiError) as e:
        st.devices.add(vera, "второе", notify=True)
    assert e.value.data.get("why") == NO_SEAT and _limit(st, vera) == 1


def test_the_owner_does_not_add_a_seat_to_himself(st):
    vera = st.user(500, limit=1)
    st.devices.add(vera, "первое")
    own = _as_owner(st, vera, 500)
    st.calls.clear()
    with pytest.raises(ApiError) as e:
        own.add(vera, "второе", add_slot=True)
    assert (e.value.name, e.value.data.get("why")) == ("denied", ROLE)
    assert _limit(st, vera) == 1 and _devices(st, vera) == ["первое"] and st.calls == []
    with pytest.raises(ApiError) as e:
        own.add(vera, "второе")                              # без места — прежний отказ
    assert e.value.data.get("why") == NO_SEAT


def test_the_own_process_adds_the_seat(st):
    vera = st.user(500, limit=1)
    st.devices.add(vera, "первое")
    st.actor = None
    st.devices.add(vera, "второе", add_slot=True)
    assert _limit(st, vera) == 2


def test_a_missing_profile_is_refused_before_the_role(st):
    with pytest.raises(ApiError) as e:
        _as_owner(st, 10 ** 6, 500).add(10 ** 6, "x", add_slot=True)
    assert e.value.data.get("why") == NO_PROFILE


def test_a_seat_that_was_not_written_takes_the_device_away(st, monkeypatch):
    vera = st.user(500, limit=1)
    first = st.devices.add(vera, "первое")

    def refuse(profile, device_limit, notify=False, plain=False):
        raise RuntimeError("DUMMY-limit-refused")
    monkeypatch.setattr(st.users, "limit_put", refuse)
    st.calls.clear()
    with pytest.raises(RuntimeError, match="DUMMY-limit-refused"):
        st.devices.add(vera, "второе", notify=True, add_slot=True)
    assert _devices(st, vera) == ["первое"] and _limit(st, vera) == 1
    assert set(st.host.peers) == {st.key_of(first.id)}, "пир убранного устройства остался в ядре"
    assert st.rows.dropped[-1][1] is None, "откат ушёл в историю"
    assert st.rows_of("SELECT COUNT(*) FROM devices_histories") == [(0,)]
    assert st.blocks.inherited == [first.id], "причины профиля легли на устройство, которого нет"


def test_a_peer_the_host_refused_leaves_the_limit_alone(st, monkeypatch):
    vera = st.user(500, limit=1)
    st.devices.add(vera, "первое")
    seen = _watch_limit(st, monkeypatch)
    st.host.refuse_add = {"DUMMY-pub-2"}
    with pytest.raises(ApiError) as e:
        st.devices.add(vera, "второе", notify=True, add_slot=True)
    assert e.value.data.get("why") == CORE
    assert seen == [] and _limit(st, vera) == 1 and _devices(st, vera) == ["первое"]


# ── устройство для передачи ──────────────────────────────────────────────────

def test_a_device_for_handover_is_added_limited_and_coded_in_that_order(st):
    vera = st.user(500)
    st.calls.clear()
    got = st.devices.add_handover(vera, "Другу", 5 * GB)
    dev = got.device
    assert (dev.profile, dev.name, dev.holder, dev.handover) == (vera, "Другу", None, True)
    assert st.devices.get(dev.id).handover and st.ident.code_live("holder", dev.id)
    assert st.traffic.limits == {dev.id: 5 * GB}
    names = [c[0] for c in st.calls]
    assert names.index("peer_add") < names.index("traffic.limit"), "предел — до пира"
    # код — тот, что предъявит друг: он становится держателем
    st.claim(got.issued.code, 600, "Пётр")
    assert st.devices.get(dev.id).holder is not None


def test_no_limit_does_not_call_the_traffic_module_at_all(st):
    vera = st.user(500)
    lone = Devices(st.kernel, clock=st.clock, identity=st.ident, users=st.users, blocks=st.blocks, ports=st.ports,
                   actor=lambda: st.actor)                    # сборка без модуля трафика
    got = lone.add_handover(vera, "Другу")
    assert got.issued.code and st.traffic.limits == {}
    with pytest.raises(RuntimeError):
        lone.add_handover(vera, "Другу-2", GB)               # предел задать некому — и устройства нет
    assert _devices(st, vera) == ["Другу"]


def test_a_refused_limit_takes_the_device_away_without_a_trace(st):
    vera = st.user(500)
    st.traffic.refuse = ApiError("failed", {"why": "over_profile", "limit": GB})
    with pytest.raises(ApiError) as e:
        st.devices.add_handover(vera, "Другу", 5 * GB)
    assert e.value.data == {"why": "over_profile", "limit": GB}, "отказ модуля трафика дошёл не как есть"
    assert _devices(st, vera) == [] and st.host.peers == {}
    assert st.rows.dropped[-1][1] is None
    assert st.rows_of("SELECT COUNT(*) FROM devices_histories") == [(0,)]
    assert st.rows_of("SELECT COUNT(*) FROM claims") == [(0,)], "код передачи выпущен на устройство, которого нет"


def test_a_code_that_was_not_issued_takes_the_device_and_its_limit_away(st, monkeypatch):
    vera = st.user(500)

    def refuse(purpose, target):
        raise RuntimeError("DUMMY-code-refused")
    monkeypatch.setattr(st.ident, "code_issue", refuse)
    with pytest.raises(RuntimeError, match="DUMMY-code-refused"):
        st.devices.add_handover(vera, "Другу", 5 * GB)
    assert _devices(st, vera) == [] and st.host.peers == {}
    assert st.devices.count(vera) == 0, "место занято устройством без кода передачи"


def test_after_a_refused_write_lock_the_thread_commits_as_before(st, monkeypatch):
    """Предел и код пишутся под замком записи с первой строки: чужой писатель держит замок — действие
    отказывает, а следующее того же потока коммитит."""
    import sqlite3
    vera = st.user(500)
    other = sqlite3.connect(st.kernel.path)
    add = st.host.peer_add

    def locked_after(public_key, preshared_key, address, iface=None):
        add(public_key, preshared_key, address, iface)
        other.execute("BEGIN IMMEDIATE")                     # устройство заведено — замок берёт чужой писатель
    monkeypatch.setattr(st.host, "peer_add", locked_after)
    try:
        with pytest.raises(sqlite3.OperationalError):
            st.devices.add_handover(vera, "Другу", GB)
    finally:
        other.rollback()
        other.close()
    monkeypatch.setattr(st.host, "peer_add", add)
    assert not st.kernel.conn().in_transaction
    assert st.rows_of("SELECT COUNT(*) FROM claims") == [(0,)] and st.traffic.limits == {}
    got = st.devices.add_handover(vera, "Другу-2", GB)
    assert st.devices.get(got.device.id).handover, "запись после отказа замка не закоммичена"


def test_a_refused_add_leaves_nothing_and_asks_neither_the_limit_nor_the_code(st):
    vera = st.user(500, limit=1)
    st.devices.add(vera, "первое")
    st.calls.clear()
    with pytest.raises(ApiError) as e:
        st.devices.add_handover(vera, "Другу", GB)
    assert e.value.data.get("why") == NO_SEAT
    assert st.calls == [] and _devices(st, vera) == ["первое"]


def test_the_undo_takes_the_twin_of_the_window_too(st):
    vera = st.user(500)
    st.migration.window = True
    st.traffic.refuse = ApiError("failed", {"why": "over_profile", "limit": GB})
    with pytest.raises(ApiError):
        st.devices.add_handover(vera, "Другу", 5 * GB)
    assert st.rows_of("SELECT COUNT(*) FROM devices") == [(0,)], "двойник окна переезда остался"
    assert st.host.peers == {}
    assert len(st.rows.dropped) == 2 and all(reason is None for _device, reason in st.rows.dropped)


def test_the_undo_lifts_the_block_of_a_device_born_closed(st):
    vera = st.user(500)
    st.blocks.owes[vera] = ["expiry"]                        # профиль закрыт: устройство родилось закрытым
    st.traffic.refuse = ApiError("failed", {"why": "over_profile", "limit": GB})
    with pytest.raises(ApiError):
        st.devices.add_handover(vera, "Другу", 5 * GB)
    assert st.host.blocked and st.host.unblocked == st.host.blocked, "блокировка адреса убранного устройства осталась"


def test_the_undo_resyncs_the_routing_sets_of_a_routed_profile(st):
    vera = st.user(500)
    with st.kernel.tx():
        st.kernel.conn().execute("UPDATE clients SET routing_allowed = 1 WHERE id = ?", (vera,))
    st.traffic.refuse = ApiError("failed", {"why": "over_profile", "limit": GB})
    with pytest.raises(ApiError):
        st.devices.add_handover(vera, "Другу", 5 * GB)
    assert st.routing.syncs == 2, "адрес убранного устройства остался в наборах доступа через шлюзы"


def test_an_undo_the_host_refused_keeps_the_record_names_it_and_raises_the_step_refusal(st, caplog):
    vera = st.user(500)
    st.traffic.refuse = ApiError("failed", {"why": "over_profile", "limit": GB})
    st.host.refuse_remove = {"DUMMY-pub-1"}
    with caplog.at_level("WARNING"):
        with pytest.raises(ApiError) as e:
            st.devices.add_handover(vera, "Другу", 5 * GB)
    assert e.value.data.get("why") == "over_profile", "наверх ушёл отказ отката, а не шага"
    assert _devices(st, vera) == ["Другу"] and "DUMMY-pub-1" in st.host.peers, "запись убрана при живом пире"
    [line] = [r.getMessage() for r in caplog.records if "откат" in r.getMessage()]
    assert "core" in line and "DUMMY-host-says-no" in line
