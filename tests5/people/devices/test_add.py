"""Заведение устройства: выдача адреса, запись и строки соседей одной транзакцией, затем пир; места.

Цена ошибки: два устройства получают один адрес (у обоих рвётся связь); устройству выдаётся адрес
сервера `.1` или адрес чужого пира конфига, или адрес, которому ещё доверяет шлюз; пир не встал, а
запись осталась и занимает место и адрес; новое устройство закрытого профиля успевает получить доступ;
владелец узнаёт о своём же действии, а о действии администратора — нет.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.devices import needs as devices_needs
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To
from tests5.kit.neighbour import fake_call

from ..users._make import ref, why
from ._make import MAIN, NEXT


def test_the_first_device_gets_dot_two_with_a_peer_on_the_main_interface(w):
    p = w.user(700)
    d = w.devices.get(w.dev(p, "Phone"))
    assert (d.profile, d.holder, d.name, d.address, d.iface) == (p, None, "Phone", "192.0.2.2", MAIN)
    assert (d.keyed, d.gateway, d.foreign, d.handover, d.pair, d.twin_of, d.visible) == \
        (True, False, False, False, None, None, True)
    pub = w.devices.secret(d.id).public_key
    assert w.wires.peers[MAIN] == {pub: "192.0.2.2"}, "пир устройства не встал в конфиг с его адресом"


def test_addresses_go_up_and_a_freed_one_is_given_again(w):
    p = w.user(700, limit=0)
    ids = [w.dev(p, n) for n in "abc"]
    assert [w.devices.get(d).address for d in ids] == ["192.0.2.2", "192.0.2.3", "192.0.2.4"]
    w.devices.remove(ids[1])
    assert w.devices.get(w.dev(p, "d")).address == "192.0.2.3", "освобождённый адрес не выдан первым"


def test_addresses_never_start_below_two_even_if_the_file_says_one(make):
    w = make(settings={"app.network.ip_host_start": 1})
    p = w.user(700)
    assert w.devices.get(w.dev(p)).address == "192.0.2.2", "устройству выдан адрес сервера .1"


def test_the_pool_start_from_the_settings_is_kept(make):
    w = make(settings={"app.network.ip_host_start": 10})
    assert w.devices.get(w.dev(w.user(700))).address == "192.0.2.10"


def test_a_foreign_peer_of_the_config_keeps_its_address(w):
    w.wires.foreign("DUMMYforeign", "192.0.2.2")
    assert w.devices.get(w.dev(w.user(700))).address == "192.0.2.3", "выдан адрес пира, стоящего в конфиге"


def test_addresses_the_gateways_still_trust_are_not_given(make):
    reserved = fake_call(devices_needs.Reserved)
    reserved.answer({"192.0.2.2", "192.0.2.3"})
    w = make(reserved=reserved)
    assert w.devices.get(w.dev(w.user(700))).address == "192.0.2.4", "выдан адрес, которому доверяет шлюз"


def test_a_full_pool_is_refused_and_leaves_nothing(make):
    w = make(settings={"app.network.ip_host_start": 2, "app.network.ip_host_end": 3})
    p = w.user(700)
    w.dev(p, "a")
    w.dev(p, "b")
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.add(p, "c")
    assert why(e) == ("failed", "pool_full")
    assert len(w.devices.of_profile(p)) == 2 and len(w.wires.peers[MAIN]) == 2


def test_a_missing_profile_is_refused(w):
    with pytest.raises(ApiError) as e:
        w.devices.add(4242, "Phone")
    assert why(e) == ("failed", "no_profile")


def test_no_free_seat_is_refused(w):
    p = w.user(700, limit=1)
    w.dev(p)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.add(p, "Second")
    assert why(e) == ("failed", "no_seat")
    assert w.devices.seats(p).free is False


def test_a_finished_migration_waiting_for_restart_refuses_new_devices(w):
    p = w.user(700)
    w.window.restart_pending()
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.add(p, "Phone")
    assert e.value.name == "busy" and e.value.data == {"why": "restart"}
    assert w.wires.peers[MAIN] == {}


def test_seats_count_used_and_limit(w):
    p = w.user(700, limit=2)
    assert (w.devices.seats(p).used, w.devices.seats(p).limit, w.devices.seats(p).free) == (0, 2, True)
    w.dev(p)
    s = w.devices.seats(p)
    assert (s.profile, s.used, s.limit, s.free) == (p, 1, 2, True)


def test_the_service_profile_has_no_seat_limit(w):
    s = w.devices.seats(w.users.service())
    assert s.limit == 0 and s.free is True


# ── порядок с хостом и строки соседей ────────────────────────────────────────

def test_the_record_is_born_with_every_lifecycle_in_layer_order(w):
    p = w.user(700)
    d = w.dev(p)
    born = w.life.of("device_born")
    assert born == [(n, (d, p)) for n in ("blocks.Lifecycle", "traffic.Lifecycle", "slots.Lifecycle",
                                          "routing.Lifecycle")], "строки соседей не узнали о новой записи"


def test_a_failing_lifecycle_takes_the_record_back_and_no_peer_is_put(w):
    """Запись и `device_born` — одна транзакция до пира: сбой соседа — ни записи, ни пира."""
    p = w.user(700)
    fakes = dict(zip(("blocks", "traffic", "slots", "routing"), w.binds["devices.lifecycle"].get()))
    fakes["routing"].reset("device_born").raises("device_born", RuntimeError("DUMMY: сбой соседа"))
    with w.as_(700), pytest.raises(RuntimeError):
        w.devices.add(p, "Phone")
    assert w.devices.of_profile(p) == [] and w.wires.peers[MAIN] == {}, "запись или пир остались после отката"
    assert w.devices.seats(p).used == 0


def test_a_peer_the_host_refused_takes_the_record_away(w):
    p = w.user(700)
    err = w.wires.refuse("put")
    with w.as_(700), pytest.raises(HostRefused) as e:
        w.devices.add(p, "Phone")
    assert e.value.refusal == err.refusal, "отказ службы хоста не отдан как есть"
    assert w.devices.of_profile(p) == [], "запись осталась без пира"
    assert w.life.of("device_leaving") == [(n, (a[0], False)) for n, a in w.life.of("device_born")], \
        "соседям небывшего устройства не сказано убрать строки без архива"
    w.wires.heal("put")
    assert w.devices.get(w.dev(p)).address == "192.0.2.2", "адрес неудачной записи не освободился"


def test_the_record_comes_before_the_peer(w):
    """Пир ставится после записи, и запись к этому моменту закоммичена: в момент `put` устройство видит
    чтение из другого потока (своё соединение, вне транзакции записи). Пир, поставленный изнутри
    транзакции записи, на откате коммита остался бы на хосте без записи — адрес занят пиром-сиротой."""
    p = w.user(700)
    seen: list[int] = []
    put = w.wires._put

    def outside() -> int:
        got: list[int] = []
        reader = threading.Thread(target=lambda: got.append(len(w.devices.wire())))
        reader.start()
        reader.join(timeout=30)
        assert got, "чтение из другого потока не вернулось"
        return got[0]

    def spy(iface, pub, psk, address):
        seen.append(outside())
        return put(iface, pub, psk, address)

    w.wires.port.reset("put").answer_with("put", spy)
    w.dev(p)
    assert seen == [1], "пир поставлен раньше, чем запись устройства закоммичена"


def test_the_record_commit_reaches_the_kernel_before_the_peer(w):
    """То же глазами ядра: коммит транзакции записи (её владелец — `devices`) приходит подписчикам коммитов
    раньше постановки пира."""
    p = w.user(700)
    order: list[str] = []
    w.kernel.on_commit(lambda commit: order.append("commit:devices") if "devices" in commit.owners else None)
    put = w.wires._put

    def spy(iface, pub, psk, address):
        order.append("put")
        return put(iface, pub, psk, address)

    w.wires.port.reset("put").answer_with("put", spy)
    w.dev(p)
    assert "put" in order and "commit:devices" in order[:order.index("put")], \
        f"пир поставлен до коммита записи устройства: {order}"


def test_two_adds_at_once_get_two_addresses(w):
    p = w.user(700)
    q = w.user(701)
    start = threading.Barrier(2)
    got: dict[str, object] = {}

    def add(profile, tg, key):
        start.wait(timeout=10)
        with w.as_(tg):
            got[key] = w.devices.add(profile, key).address

    threads = [threading.Thread(target=add, args=(p, 700, "a")), threading.Thread(target=add, args=(q, 701, "b"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert set(got) == {"a", "b"} and got["a"] != got["b"], f"два добавления разом: {got}"


# ── места вместе с устройством и слова ───────────────────────────────────────

def test_an_owner_cannot_add_a_seat_with_the_device(w):
    p = w.user(700, limit=1)
    w.dev(p)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.add(p, "Second", add_slot=True)
    assert why(e) == ("denied", "role")
    assert len(w.devices.of_profile(p)) == 1


def test_the_admin_adds_a_device_with_a_seat_and_the_owner_hears_both(w):
    w.admin(1)
    p = w.user(700, limit=1)
    w.dev(p)
    w.events("users").clear()
    with w.as_(1):
        d = w.devices.add(p, "Second", add_slot=True)
    assert w.users.get(p).device_limit == 2, "место не добавлено под устройство"
    assert [dict(e.fields) for e in w.events("users").of("evt_profile_terms_changed")] == \
        [{"profile": ref(p, "Ann"), "before": 1, "after": 2}]
    added = w.events("devices").of("evt_device_added")
    assert [(e.variant, dict(e.fields)) for e in added] == \
        [("by_admin", {"profile": ref(p, "Ann"), "device": ref(d.id, "Second"), "used": 2, "limit": 2})]
    assert added[0].to == (To("user", w.participant_of(p)),)


def test_the_admin_adding_to_a_user_tells_him_and_the_owner_adding_tells_nobody(w):
    w.admin(1)
    p = w.user(700)
    w.dev(p, as_=700)
    assert w.events("devices").of("evt_device_added") == [], "владельцу сказано о его же действии"
    with w.as_(1):
        w.devices.add(p, "FromAdmin")
    assert [e.variant for e in w.events("devices").of("evt_device_added")] == ["by_admin"]


def test_the_admin_adding_to_his_own_profile_tells_nobody(w):
    adm = w.admin(1)
    with w.as_(1):
        w.devices.add(adm, "Laptop")
    assert w.events("devices").of("evt_device_added") == []


# ── составное действие: двойник и место ──────────────────────────────────────

def test_a_twin_that_was_not_born_leaves_the_device_with_its_original_record(w):
    """В окне переезда двойник не родился (переезд отказал): устройство всё равно заведено, ответ — исходная
    запись на основном интерфейсе, отказа нет — двойника доберёт переезд. Отказ всего `add` оставил бы
    человека без устройства из-за чужого шага."""
    w.wires.window()
    w.window.open()
    p = w.user(700)
    w.window.port.reset("twin").raises("twin", ApiError("failed", {"why": "DUMMY"}))
    with w.as_(700):
        d = w.devices.add(p, "Phone")
    assert (d.iface, d.twin_of, d.address) == (MAIN, None, "192.0.2.2"), "ответ — не исходная запись"
    assert [x.id for x in w.devices.pair(d.id)] == [d.id], "без двойника пара не из одной записи"
    assert [x.id for x in w.devices.of_profile(p)] == [d.id], "устройство не заведено"
    assert w.wires.peers[MAIN] == {w.devices.secret(d.id).public_key: "192.0.2.2"}, "пир исходной записи не встал"
    assert w.wires.peers[NEXT] == {}
    assert len(w.window.port.calls_of("twin")) == 1, "двойника не просили у переезда"


def test_a_seat_that_was_not_written_takes_the_new_device_away(w):
    """Устройство с местом: место не записалось — новое устройство убирается целиком (ни записи, ни пира, строки
    соседей — без архива), наверх — отказ шага места; ни слова о месте, ни слова об устройстве. Иначе у
    профиля устройство сверх предела, а администратор видит отказ и заводит его ещё раз."""
    w.admin(1)
    p = w.user(700, limit=1)
    first = w.dev(p)
    first_pub = w.devices.secret(first).public_key
    w.events("users").clear()
    w.events("devices").clear()
    born = len(w.life.of("device_born"))
    w.ports["devices.users"].broken.add("limit_raise")
    with w.as_(1), pytest.raises(ApiError) as e:
        w.devices.add(p, "Second", add_slot=True)
    assert why(e) == ("unavailable", "DUMMY"), "наверх ушёл не отказ шага места"
    assert [x.id for x in w.devices.of_profile(p)] == [first], "устройство без места осталось"
    assert w.wires.peers[MAIN] == {first_pub: "192.0.2.2"}, "пир устройства без места остался"
    new = {a[0] for _, a in w.life.of("device_born")[born:]}
    assert len(new) == 1, "новая запись не родилась у соседей или родилась не одна"
    assert w.life.of("device_leaving") == [(n, (next(iter(new)), False)) for n in
                                           ("blocks.Lifecycle", "traffic.Lifecycle", "slots.Lifecycle",
                                            "routing.Lifecycle")], "строки соседей убраны не как у небывшего"
    assert w.users.get(p).device_limit == 1
    assert w.events("devices").of("evt_device_added") == [], "слово об устройстве, которого нет"
    assert w.events("users").of("evt_profile_terms_changed") == [], "слово о месте, которое не записалось"


def test_an_address_the_base_already_holds_is_refused_as_busy_and_leaves_nothing(w, monkeypatch):
    """Адрес, выбранный мимо базы, уже за записью — отказ уникальности базы: `address_busy`, второй записи и
    пира нет, строки соседей не заведены."""
    from awgbot.agent.devices import _add
    from awgbot.proto.types import Addr4

    p = w.user(700, limit=0)
    first = w.dev(p, "a")
    peers, born = dict(w.wires.peers[MAIN]), list(w.life.of("device_born"))
    monkeypatch.setattr(_add, "free", lambda core, lane, prefix: Addr4("192.0.2.2"))
    with pytest.raises(ApiError) as e:
        w.dev(p, "b")
    assert why(e) == ("failed", "address_busy")
    assert [d.id for d in w.devices.of_profile(p)] == [first]
    assert w.wires.peers[MAIN] == peers and list(w.life.of("device_born")) == born
