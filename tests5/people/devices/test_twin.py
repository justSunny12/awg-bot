"""Пара переезда: две записи одного устройства; всё, что меняет устройство, — с обеими.

Цена ошибки: удаление в окне переезда оставляет второй пир (устройство «удалено», а связь есть) или
блокировку старого адреса, которая достаётся следующему устройству; переименование меняет только одну
запись — после переезда у устройства прежнее имя; обе записи получают одни ключи; финал
переезда оставляет строки соседей осиротевшими.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.devices.model import Lane
from awgbot.proto.errors import ApiError

from tests5.people.users._make import PSK

from ._make import MAIN, NEXT, PREFIX


def _window(w):
    w.wires.window()
    w.window.open()


def _original(w, d):
    """Исходная запись пары и двойник: `add` в окне отвечает записью, чей конфиг выдают, — двойником."""
    first, twin = sorted(w.devices.pair(d), key=lambda x: x.twin_of is not None)
    return first.id, twin.id


def test_in_the_window_a_new_device_is_born_in_pair(w):
    _window(w)
    p = w.user(700)
    d = w.dev(p)
    pair = w.devices.pair(d)
    assert len(pair) == 2 and pair[0].id == d
    twin, first = pair
    assert twin.twin_of is not None, "в окне переезда человеку выдан конфиг старой записи, а не новой"
    assert (first.pair, twin.pair, twin.twin_of) == (twin.id, first.id, first.id)
    assert (first.iface, twin.iface) == (MAIN, NEXT)
    assert twin.address.startswith("198.51.100.") and twin.address != "198.51.100.1"
    assert (twin.profile, twin.name) == (p, first.name)
    assert w.devices.secret(first.id).public_key != w.devices.secret(twin.id).public_key, "у записей пары одни ключи"
    assert len(w.wires.peers[MAIN]) == 1 and len(w.wires.peers[NEXT]) == 1


def test_the_pair_takes_one_seat_and_one_line(w):
    _window(w)
    p = w.user(700, limit=1)
    w.dev(p)
    assert w.devices.seats(p).used == 1
    assert len(w.devices.list(p).items) == 1, "пара видна человеку двумя записями"
    assert len(w.devices.of_profile(p)) == 1
    assert len(w.devices.all()) == 2 and len(w.devices.wire()) == 2


@pytest.mark.parametrize("by", ["original", "twin"])
def test_remove_by_either_record_takes_both_peers_and_tells_lifecycle_for_both(w, by):
    """Снятие любой записью пары — и исходной, и двойником (его конфиг у человека) — уводит оба пира с обоих
    интерфейсов: иначе «удалённое» устройство продолжает подключаться по оставшемуся."""
    _window(w)
    p = w.user(700)
    original, twin = _original(w, w.dev(p))
    w.devices.remove({"original": original, "twin": twin}[by])
    assert w.wires.peers[MAIN] == {}, "пир исходной записи остался на прежнем интерфейсе"
    assert w.wires.peers[NEXT] == {}, "пир двойника остался на интерфейсе окна"
    for name in ("blocks.Lifecycle", "traffic.Lifecycle", "slots.Lifecycle", "routing.Lifecycle"):
        leaving = sorted(a for n, a in w.life.of("device_leaving") if n == name)
        assert leaving == sorted([(original, True), (twin, True)]), \
            f"{name}: строки соседей убраны не у каждой записи пары: {leaving}"
    assert w.devices.pair(original) == [] and w.devices.pair(twin) == [] and w.devices.of_profile(p) == []


def test_rename_renames_both_records(w):
    _window(w)
    d = w.dev(w.user(700), "Old")
    w.devices.rename(d, "New")
    assert [x.name for x in w.devices.pair(d)] == ["New", "New"]


def test_rekey_gives_each_record_its_own_new_keys(w):
    _window(w)
    d = w.dev(w.user(700))
    other = w.devices.pair(d)[1].id                   # вторая запись пары (`add` в окне ответил двойником)
    before = {w.devices.secret(d).public_key, w.devices.secret(other).public_key}
    w.devices.rekey(d)
    after = {w.devices.secret(d).public_key, w.devices.secret(other).public_key}
    assert len(after) == 2 and not before & after


def test_gateway_put_marks_both_records(w):
    _window(w)
    d = w.dev(w.user(700))
    w.devices.gateway_put(d, True)
    assert [x.gateway for x in w.devices.pair(d)] == [True, True]
    assert w.life.of("slot_left") == []


def test_leaving_the_slot_is_told_to_the_neighbours_by_each_record_once(w):
    _window(w)
    d = w.dev(w.user(700))
    pair = {x.id for x in w.devices.pair(d)}
    w.devices.gateway_put(d, True)
    w.devices.gateway_put(d, False)
    w.devices.gateway_put(d, False)                      # уже не в слоте — говорить нечего
    told = [a for n, a in w.life.of("slot_left") if n == "traffic.Lifecycle"]
    assert len(told) == 2 and {a[0] for a in told} == pair


def test_twin_keep_leaves_the_twin_as_the_only_record(w):
    _window(w)
    d, twin = _original(w, w.dev(w.user(700)))
    assert w.devices.twin_keep(d) is True
    left = w.devices.pair(twin)
    assert [x.id for x in left] == [twin] and (left[0].twin_of, left[0].pair) == (None, None)
    assert w.wires.peers[MAIN] == {} and len(w.wires.peers[NEXT]) == 1
    assert [a for n, a in w.life.of("device_leaving") if n == "blocks.Lifecycle"] == [(d, True)]
    assert w.devices.twin_keep(twin) is False


def test_twin_keep_before_the_promotion_keeps_the_twin_on_the_window_interface(w):
    """Финал пары раньше повышения интерфейса окна: запись остаётся на интерфейсе окна, а не «на основном»,
    которым до повышения считается прежний."""
    _window(w)
    d, twin = _original(w, w.dev(w.user(700)))
    assert w.devices.twin_keep(d) is True
    assert w.devices.get(twin).iface == NEXT, "запись после финала пары указала на прежний основной интерфейс"
    assert [x.iface for x in w.devices.wire() if x.device == twin] == [NEXT]


def test_a_code_issued_in_the_window_stays_after_the_finish(w):
    _window(w)
    d, twin = _original(w, w.dev(w.user(700)))
    with w.as_(700):
        w.devices.handover(twin)
    assert w.devices.twin_keep(d) is True
    assert w.identity.code_live("holder", twin), "финал переезда погасил код передачи"


def test_twin_add_twice_gives_the_same_twin_and_is_born_for_the_neighbours(w):
    w.wires.window()
    d = w.dev(w.user(700))
    t1 = w.devices.twin_add(d, NEXT)
    assert w.devices.twin_add(d, NEXT) == t1
    born = [a for n, a in w.life.of("device_born") if n == "blocks.Lifecycle"]
    assert born == [(d, w.devices.get(d).profile), (t1, w.devices.get(d).profile)]


def test_the_handover_code_stays_with_the_original_record(w):
    w.wires.window()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.devices.handover(d)
    t = w.devices.twin_add(d, NEXT)
    assert w.identity.code_live("holder", d) and not w.identity.code_live("holder", t)


def test_iface_promoted_empties_the_window_names_and_names_the_rest_by_the_former_main(w):
    """Пустое имя интерфейса у записи — всегда основной: на повышении окна записи на прежнем получают его имя,
    записи окна — пустое. Порядок обновлений — смысл: наоборот, записи окна получили бы имя прежнего."""
    _window(w)
    d, twin = _original(w, w.dev(w.user(700)))
    kept, kept_twin = _original(w, w.dev(w.user(701)))
    assert w.devices.twin_keep(kept) is True
    assert w.devices.iface_promoted(MAIN, NEXT) == 3
    w.wires.lanes = [Lane(name=NEXT), Lane(name=MAIN)]          # так полосы видит `peers` после повышения
    got = {x.device: x.iface for x in w.devices.wire()}
    assert got == {d: MAIN, twin: NEXT, kept_twin: NEXT}, got


def test_a_promotion_between_the_lane_read_and_the_birth_refuses_the_add(w):
    """Повышение встало между чтением полос (`add`, до замка) и рождением: полоса уже не основная — выдача
    отвечает `busy{why: restart}`, записи нет (на уходящем интерфейсе устройство не работало бы)."""
    real = w.wires.port

    def prefix(iface):
        w.wires.lanes = [Lane(name=NEXT)]                # повышение — между чтением и рождением
        return PREFIX[iface]
    real.reset("prefix").answer_with("prefix", prefix)
    p = w.user(700)
    with pytest.raises(ApiError) as e:
        w.dev(p)
    assert (e.value.name, e.value.data) == ("busy", {"why": "restart"}), e.value
    assert w.devices.wire() == [] and w.wires.peers[MAIN] == {}, "запись легла на прежний основной"


def test_quarantine_names_the_record_by_the_roles_inside_its_transaction(w, monkeypatch):
    """Повышение встало между началом записи карантина и самой записью: имя интерфейса — по ролям после
    повышения (запись на прежнем основном — с его именем)."""
    store = w.devices._core.store
    real = store.by_address

    def by_address(address):
        w.wires.lanes = [Lane(name=NEXT)]                # повышение — внутри записи, до выбора имени
        return real(address)
    monkeypatch.setattr(store, "by_address", by_address)
    key = base64.b64encode(b"\xab" * 32).decode()
    q = w.devices.quarantine(key, key, "192.0.2.77", MAIN)
    got = {x.device: x for x in w.devices.wire()}[q]
    assert (got.iface, got.main) == (MAIN, False), "запись карантина названа по чтению до повышения"


def test_twin_add_names_the_twin_by_the_roles_inside_the_birth_transaction(w):
    """Повышение окна встало между чтением полос двойником и рождением: двойник на новом основном — без имени."""
    w.wires.window()
    d = w.dev(w.user(700))

    def psk(iface):
        w.wires.lanes = [Lane(name=NEXT)]                # окно повышено — между чтением полос и записью
        return PSK
    w.wires.port.reset("psk").answer_with("psk", psk)
    t = w.devices.twin_add(d, NEXT)
    got = {x.device: x for x in w.devices.wire()}[t]
    assert (got.iface, got.main) == (NEXT, True), "двойник назван по чтению полос до повышения"


def test_a_code_for_one_record_of_the_pair_puts_out_the_code_of_the_other(w):
    """Код выпущен по карточке с номером прежней записи, пока у двойника жив свой: живи оба, второй предъявивший молча
    вытеснил бы первого."""
    _window(w)
    d = w.dev(w.user(700))
    first, twin = _original(w, d)
    with w.as_(700):
        old = w.devices.handover(twin).code
        new = w.devices.handover(first).code
    with w.as_(900), pytest.raises(ApiError) as e:
        w.identity.claim(old, "", "")
    assert e.value.data.get("why") == "code_unknown", "у устройства два живых кода передачи"
    with w.as_(800):
        w.identity.claim(new, "", "")
    assert w.devices.get(first).holder == w.devices.get(twin).holder is not None


def test_a_device_already_taken_is_not_taken_over_by_a_second_code(w):
    """Второй живой код, откуда бы он ни взялся, держателя не сменяет."""
    _window(w)
    d = w.dev(w.user(700))
    first, twin = _original(w, d)
    with w.as_(700):
        code = w.devices.handover(first).code
        with w.kernel.tx(immediate=True):
            other = w.identity.code_issue("holder", twin).code
    with w.as_(800):
        w.identity.claim(code, "", "")
    was = w.devices.get(first).holder
    with w.as_(900), pytest.raises(ApiError) as e:
        w.identity.claim(other, "", "")
    assert e.value.data.get("why") == "target_gone" and w.devices.get(first).holder == was


def test_a_name_typed_in_two_lines_is_kept_as_one(w):
    """Перевод строки в имени ломал бы каждый экран, где оно показано, а переименовать — с них же."""
    d = w.dev(w.user(700), "My\n  phone")
    assert w.devices.get(d).name == "My phone"
    w.devices.rename(d, "Old\nphone")
    assert w.devices.get(d).name == "Old phone"
