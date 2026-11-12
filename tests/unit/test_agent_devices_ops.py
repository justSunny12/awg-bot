"""Модуль устройств агента на его договоре: чтения, добавление и удаление с
ядром, переименование, смена ключей, перевод другому владельцу, передача кодом.

Цена ошибки: запись без пира или пир без записи — устройство, которое не
работает, или доступ, которого никто не видит; второй пир пары, оставшийся
после удаления, — призрачный доступ; ключи, не вернувшиеся после отказа, —
человек без связи; держатель устройств двух владельцев — нет ответа, чьё оно;
код, сгоревший на отказе, — передачу не повторить.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices.model import (ADDRESS_BUSY, ADMIN, CORE, GATEWAY, HELD, NO_DEVICE, NO_KEY, NO_PROFILE,
                                        NO_SEAT, OTHER_DONOR, OWN_DEVICE, RESTART_PENDING)
from awgbot.agent.devices.ops import DELETED
from awgbot.agent.devices._handover import HOLDER_NAME
from awgbot.agent.identity.model import CODE_UNKNOWN, TARGET_GONE
from awgbot.proto.errors import ApiError
from tests.devicesstand import PREFIX, DevicesStand, LegacyRefusal
from tests.identstand import tg

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    stand = DevicesStand(tmp_path / "devices.db")
    yield stand
    stand.close()


def _why(excinfo) -> object:
    return excinfo.value.data.get("why")


def _refused(fn, *args):
    with pytest.raises(ApiError) as e:
        fn(*args)
    assert e.value.name == "failed"
    return e


def _keyless(st, profile: int, address: str = "203.0.113.9") -> int:
    """Запись без закрытого ключа — пир заведён не сервером."""
    return st.rows.new(profile, "чужой", "DUMMY-keyless", "DUMMY-psk", address, None, "")


# ── чтение ───────────────────────────────────────────────────────────────────

def test_get_speaks_the_contract_and_a_missing_device_is_refused(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    got = st.devices.get(dev.id)
    assert (got.profile, got.holder, got.name, got.address, got.iface) == (vera, None, "Телефон", f"{PREFIX}.2", "awg0")
    assert got.keyed and not got.gateway and not got.routing and not got.handover and got.twin_of is None
    assert got.blocked == [] and got.created_at
    st.devices.mask_put(dev.id, ["user", "expiry"], [])
    assert st.devices.get(dev.id).blocked == ["expiry", "user"]
    assert _why(_refused(st.devices.get, 10 ** 6)) == NO_DEVICE


def test_list_pages_by_number_and_the_window_shows_one_record_per_device(st):
    vera = st.user(500, limit=0)
    ids = [st.devices.add(vera, f"у{i}").id for i in range(3)]
    first = st.devices.list(vera, limit=2)
    assert [d.id for d in first.items] == ids[:2] and first.next == ids[1]
    assert [d.id for d in st.devices.list(vera, after=first.next).items] == ids[2:]
    st.migration.window = True
    twin = st.migration.twin(ids[0])
    assert [d.id for d in st.devices.list(vera).items] == [ids[1], ids[2], twin]      # видна новая запись пары
    st.migration.window = False
    assert [d.id for d in st.devices.list(vera).items] == ids                          # видна старая


def test_count_takes_a_pair_for_one_seat_and_a_gateway_slot_for_a_seat(st):
    dev = st.devices.add(st.admin_profile, "Шлюз")
    other = st.devices.add(st.admin_profile, "Ноутбук")
    st.migration.window = True
    st.migration.twin(other.id)
    st.gateways.slots.add(dev.id)
    assert st.devices.count(st.admin_profile) == 2       # шлюз — место, двойник — нет: как считает предел
    assert st.devices.get(dev.id).gateway


def test_owners_wire_and_secret(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    keyless = _keyless(st, vera)
    assert st.devices.owners(dev.id).owner == vera and st.devices.owners(dev.id).holder is None
    assert (st.devices.owners(10 ** 6).owner, st.devices.owners(10 ** 6).holder) == (None, None)
    wires = {w.device: w for w in st.devices.wire()}
    assert wires[dev.id].iface == "awg0" and wires[dev.id].public_key == st.key_of(dev.id)
    st.devices.mask_put(dev.id, ["user"], [])
    assert {w.device: w.blocked for w in st.devices.wire()} == {dev.id: True, keyless: False}
    secret = st.devices.secret(dev.id)
    assert secret.private_key and secret.profile == vera and secret.iface == "awg0" and not secret.gateway
    assert st.devices.secret(keyless).private_key is None
    assert _why(_refused(st.devices.secret, 10 ** 6)) == NO_DEVICE


# ── добавление ───────────────────────────────────────────────────────────────

def test_the_address_is_the_first_one_free_of_the_base_the_live_config_and_the_gateways_trust(st):
    vera = st.user(500, limit=0)
    st.host.occupied_live = {f"{PREFIX}.3"}
    st.gateways.trust = {f"{PREFIX}.4"}
    assert [st.devices.add(vera, f"у{i}").address for i in range(2)] == [f"{PREFIX}.2", f"{PREFIX}.5"]


def test_the_record_comes_first_then_the_peer_and_both_under_the_lock(st):
    vera = st.user(500)
    st.calls.clear()
    dev = st.devices.add(vera, "Телефон")
    names = [c[0] for c in st.calls]
    assert names[:5] == ["lock", "occupied", "rows.new", "peer_add", "unlock"]
    assert all(c[-1] is True for c in st.calls if c[0] in ("occupied", "rows.new", "peer_add"))
    assert st.host.peers[st.key_of(dev.id)][1] == dev.address


def test_add_refuses_a_missing_profile_a_full_one_and_a_pending_restart(st):
    assert _why(_refused(st.devices.add, 10 ** 6, "x")) == NO_PROFILE
    vera = st.user(500, limit=1)
    st.devices.add(vera, "первое")
    assert _why(_refused(st.devices.add, vera, "второе")) == NO_SEAT
    st.migration.restart = True
    assert _why(_refused(st.devices.add, st.admin_profile, "x")) == RESTART_PENDING


def test_the_service_profile_has_no_seat_limit_and_inherits_no_reasons(st):
    service = st.users.service()
    with st.kernel.tx():
        st.kernel.conn().execute("UPDATE clients SET device_limit = 1 WHERE id = ?", (service,))
    st.devices.add(service, "а")
    st.devices.add(service, "б")
    assert st.blocks.inherited == []


def test_a_peer_the_host_refused_takes_the_record_away_without_an_archive(st):
    vera = st.user(500)
    st.host.refuse_add = {"DUMMY-pub-1"}
    e = _refused(st.devices.add, vera, "Телефон")
    assert _why(e) == CORE and e.value.data["via"] == "DUMMY-host-says-no"
    assert st.rows_of("SELECT COUNT(*) FROM devices WHERE client_id = ?", (vera,)) == [(0,)]
    assert st.rows.dropped[-1][1] is None


def test_a_record_the_base_did_not_take(st):
    vera = st.user(500)
    st.rows.taken = "UNIQUE constraint failed: devices.address"
    e = _refused(st.devices.add, vera, "Телефон")
    assert _why(e) == ADDRESS_BUSY and "devices.address" in str(e.value.data["via"])
    st.rows.taken, st.rows.refused = "DUMMY-refusal", True
    with pytest.raises(LegacyRefusal):                   # отказ следования — как его сказал прежний слой
        st.devices.add(vera, "Телефон")
    assert not st.host.peers


def test_a_new_device_gets_its_profiles_reasons_and_the_routing_it_is_allowed(st):
    vera = st.user(500)
    plain = st.devices.add(vera, "а")
    assert st.blocks.inherited == [plain.id] and not plain.routing and st.routing.syncs == 0
    with st.kernel.tx():
        st.kernel.conn().execute("UPDATE clients SET routing_allowed = 1 WHERE id = ?", (vera,))
    routed = st.devices.add(vera, "б")
    assert routed.routing and st.routing.syncs == 1


def test_in_the_window_the_device_is_born_in_pair_and_the_twin_is_the_answer(st):
    vera = st.user(500)
    st.migration.window = True
    got = st.devices.add(vera, "Телефон")
    assert got.twin_of is not None and got.iface == "awg1"
    st.migration.broken = True
    alone = st.devices.add(vera, "Планшет")                  # двойник не родился — устройство всё равно есть
    assert alone.twin_of is None and alone.iface == "awg0"


def test_a_twin_refused_by_the_migration_leaves_the_device_and_names_the_code_in_the_journal(st, monkeypatch, caplog):
    """Переезд отказал двойнику кодом: устройство выдано одно, а строка журнала называет
    причину и подробность — по голому имени отказа не понять, резерв это или пир."""
    vera = st.user(500)
    st.migration.window = True

    def refuse(device):
        raise ApiError("failed", {"why": "peer", "detail": "DUMMY-detail"})

    monkeypatch.setattr(st.migration, "twin", refuse)
    with caplog.at_level("WARNING"):
        alone = st.devices.add(vera, "Планшет")
    assert alone.twin_of is None and alone.iface == "awg0"
    said = [r.getMessage() for r in caplog.records if "Планшет" in r.getMessage()]
    assert len(said) == 1 and "peer" in said[0] and "DUMMY-detail" in said[0], said


# ── удаление и переименование ────────────────────────────────────────────────

def test_remove_takes_both_peers_then_the_block_then_the_records(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.migration.window = True
    twin = st.migration.twin(dev.id)
    st.devices.mask_put(dev.id, ["user"], [])
    key = st.key_of(dev.id)
    gone = st.devices.remove(dev.id)
    assert (gone.device, gone.name, gone.profile, gone.holder) == (dev.id, "Телефон", vera, None)
    assert [c[1:] for c in st.calls if c[0] == "peer_remove"] == [(key, "awg0"), (f"DUMMY-twin-{dev.id}", "awg1")]
    assert st.host.unblocked == [dev.address, f"198.51.100.{dev.id}"]
    assert st.rows.dropped[-2:] == [(twin, None), (dev.id, DELETED)]


def test_remove_refuses_a_missing_device_a_gateway_and_keeps_the_record_the_host_did_not_let_go(st):
    assert _why(_refused(st.devices.remove, 10 ** 6)) == NO_DEVICE
    gw = st.devices.add(st.admin_profile, "Шлюз")
    st.gateways.slots.add(gw.id)
    assert _why(_refused(st.devices.remove, gw.id)) == GATEWAY
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.host.refuse_remove = {st.key_of(dev.id)}
    assert _why(_refused(st.devices.remove, dev.id)) == CORE
    assert st.devices.get(dev.id).name == "Телефон"


def test_rename_renames_both_records_of_the_pair(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.migration.window = True
    twin = st.migration.twin(dev.id)
    assert st.devices.rename(dev.id, "Новый").name == "Новый"
    assert st.devices.get(twin).name == "Новый"
    assert _why(_refused(st.devices.rename, 10 ** 6, "x")) == NO_DEVICE


# ── ключи ────────────────────────────────────────────────────────────────────

def test_rekey_gives_each_peer_of_the_pair_its_own_keys(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.migration.window = True
    twin = st.migration.twin(dev.id)
    old = (st.key_of(dev.id), st.key_of(twin))
    st.devices.rekey(dev.id)
    new = (st.key_of(dev.id), st.key_of(twin))
    assert new[0] != old[0] and new[1] != old[1] and new[0] != new[1]
    assert set(st.host.peers) >= set(new) and not set(st.host.peers) & set(old)


def test_a_refusal_on_the_second_peer_gives_the_first_its_old_keys_back(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.migration.window = True
    twin = st.migration.twin(dev.id)
    old = (st.key_of(dev.id), st.key_of(twin))
    st.host.refuse_remove = {old[1]}
    assert _why(_refused(st.devices.rekey, dev.id)) == CORE
    assert (st.key_of(dev.id), st.key_of(twin)) == old
    assert old[0] in st.host.peers and old[1] in st.host.peers


def test_rekey_refuses_a_keyless_device_and_a_gateway(st):
    vera = st.user(500)
    assert _why(_refused(st.devices.rekey, _keyless(st, vera))) == NO_KEY
    gw = st.devices.add(st.admin_profile, "Шлюз")
    st.gateways.slots.add(gw.id)
    assert _why(_refused(st.devices.rekey, gw.id)) == GATEWAY


# ── перевод другому владельцу ────────────────────────────────────────────────

def test_move_checks_the_seat_and_add_slot_adds_one_but_never_to_no_limit(st):
    vera, petr = st.user(500), st.user(600, "Пётр", limit=1)
    st.devices.add(petr, "своё")
    dev = st.devices.add(vera, "Телефон")
    assert _why(_refused(st.devices.move, dev.id, petr)) == NO_SEAT
    moved = st.devices.move(dev.id, petr, True)
    assert moved.slot_added and moved.recipient.limit == 2 and moved.recipient.used == 2
    assert moved.donor is not None and moved.donor.profile == vera and moved.donor.used == 0
    assert not moved.rekeyed and moved.holder is None and moved.device.profile == petr
    free = st.user(700, "Лев", limit=0)
    again = st.devices.move(dev.id, free, True)
    assert not again.slot_added and again.recipient.limit == 0
    assert _why(_refused(st.devices.move, dev.id, 10 ** 6)) == NO_PROFILE


def test_a_device_held_by_someone_else_is_rekeyed_before_the_move_and_loses_its_holder(st):
    vera, lev = st.user(500), st.user(700, "Лев")
    dev = st.devices.add(vera, "Телефон")
    st.claim(st.devices.handover(dev.id).code, 800)
    holder = st.devices.get(dev.id).holder
    old = st.key_of(dev.id)
    moved = st.devices.move(dev.id, lev)
    assert moved.rekeyed and moved.holder == holder and moved.device.holder is None
    assert st.key_of(dev.id) != old


def test_a_failed_move_gives_the_old_keys_back(st):
    vera, lev = st.user(500), st.user(700, "Лев", limit=1)
    dev = st.devices.add(vera, "Телефон")
    st.claim(st.devices.handover(dev.id).code, 800)
    old = st.key_of(dev.id)
    real = st.users.limit_put

    def boom(profile, limit):
        raise RuntimeError("DUMMY-limit-failed")
    st.users.limit_put = boom
    try:
        with pytest.raises(RuntimeError):
            st.devices.move(dev.id, lev, True)
    finally:
        st.users.limit_put = real
    assert st.key_of(dev.id) == old and old in st.host.peers
    assert st.devices.get(dev.id).profile == vera


def test_move_refuses_a_gateway(st):
    gw = st.devices.add(st.admin_profile, "Шлюз")
    st.gateways.slots.add(gw.id)
    assert _why(_refused(st.devices.move, gw.id, st.user(500))) == GATEWAY


# ── передача кодом ───────────────────────────────────────────────────────────

def test_handover_issues_a_code_and_refuses_what_cannot_be_handed_over(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    issued = st.devices.handover(dev.id)
    assert issued.code.startswith("F") and st.devices.get(dev.id).handover
    again = st.devices.handover(dev.id)
    assert _why(_refused(st.claim, issued.code, 800)) == CODE_UNKNOWN      # прежний погас
    st.claim(again.code, 800)
    assert _why(_refused(st.devices.handover, dev.id)) == HELD
    assert _why(_refused(st.devices.handover, _keyless(st, vera))) == NO_KEY
    gw = st.devices.add(st.admin_profile, "Шлюз")
    st.gateways.slots.add(gw.id)
    assert _why(_refused(st.devices.handover, gw.id)) == GATEWAY


def test_the_claimer_becomes_the_holder_of_both_records_named_as_he_called_himself(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.migration.window = True
    twin = st.migration.twin(dev.id)
    st.named = "Артём"
    claimed = st.claim(st.devices.handover(twin).code, 800)
    holder = st.devices.get(twin).holder
    assert holder is not None and st.devices.get(dev.id).holder == holder
    prof = st.users.get(holder)
    assert prof.kind == "guest" and prof.name == "Артём" and prof.participant == claimed.participant
    assert not st.devices.get(twin).handover


def test_an_unnamed_claimer_is_named_by_his_binding_or_by_default(st):
    vera = st.user(500, limit=0)
    first, second = st.devices.add(vera, "а"), st.devices.add(vera, "б")
    st.ident.peer_admin_put([tg(800, "Пётр")])            # участник с подписью, без профиля
    st.claim(st.devices.handover(first.id).code, 800)
    assert st.users.get(st.devices.get(first.id).holder).name == "Пётр"
    st.claim(st.devices.handover(second.id).code, 900)
    assert st.users.get(st.devices.get(second.id).holder).name == HOLDER_NAME


def test_a_user_holds_with_his_own_profile(st):
    vera, lev = st.user(500), st.user(700, "Лев", limit=1)
    dev = st.devices.add(vera, "Телефон")
    st.claim(st.devices.handover(dev.id).code, 700)
    assert st.devices.get(dev.id).holder == lev and [d.id for d in st.devices.held(lev)] == [dev.id]
    assert st.devices.count(lev) == 0                    # чужое устройство места держателя не занимает


def test_the_completer_refuses_inside_the_claim_and_the_code_stays_alive(st):
    vera, other = st.user(500), st.user(600, "Иван")
    own = st.devices.add(vera, "своё")
    code = st.devices.handover(own.id).code
    assert _why(_refused(st.claim, code, 500)) == OWN_DEVICE
    assert _why(_refused(st.claim, code, 1)) == ADMIN
    first = st.devices.add(vera, "первое")
    st.claim(st.devices.handover(first.id).code, 800)
    foreign = st.devices.add(other, "чужое")
    foreign_code = st.devices.handover(foreign.id).code
    e = _refused(st.claim, foreign_code, 800)
    assert _why(e) == OTHER_DONOR and e.value.data["profile"] == vera
    assert st.devices.get(foreign.id).holder is None and st.devices.get(foreign.id).handover
    assert st.devices.get(own.id).handover                # код жив — его предъявят снова
    st.claim(foreign_code, 900)
    assert st.devices.get(foreign.id).holder is not None


def test_a_code_whose_device_is_gone_opens_nothing(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    code = st.devices.handover(dev.id).code
    with st.store.tx():
        st.store.delete(dev.id)
    assert _why(_refused(st.claim, code, 800)) == TARGET_GONE
    assert st.rows_of("SELECT COUNT(*) FROM clients WHERE kind = 'guest'") == [(0,)]


# ── для модулей агента ───────────────────────────────────────────────────────

def test_lost_takes_the_record_away_without_touching_the_core(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.calls.clear()
    gone = st.devices.lost(dev.id)
    assert gone.device == dev.id and st.rows.dropped[-1] == (dev.id, DELETED)
    assert not [c for c in st.calls if c[0].startswith("peer_")]
    assert _why(_refused(st.devices.lost, dev.id)) == NO_DEVICE


def test_quarantine_puts_a_foreign_peer_on_the_service_profile_without_a_private_key(st):
    did = st.devices.quarantine("DUMMY-foreign", "DUMMY-psk", "203.0.113.7", "awg1")
    got = st.devices.get(did)
    assert got.profile == st.users.service() and not got.keyed and got.iface == "awg1"
    assert got.name == "DUMMY-unknown 203.0.113.7"
    st.rows.taken = "UNIQUE constraint failed: devices.address"
    assert st.devices.quarantine("DUMMY-foreign2", "DUMMY-psk", "203.0.113.7", "") is None
    st.rows.taken, st.rows.refused = "DUMMY-refusal", True
    assert st.devices.quarantine("DUMMY-foreign3", "DUMMY-psk", "203.0.113.8", "") is None


def test_mask_put_writes_one_record_and_answers_the_reasons_after_it(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    assert st.devices.mask_put(dev.id, ["user", "paused"], []) == ["user", "paused"]
    assert st.devices.mask_put(dev.id, ["expiry"], ["user"]) == ["expiry", "paused"]
    assert st.devices.mask_put(10 ** 6, ["user"], []) == []
