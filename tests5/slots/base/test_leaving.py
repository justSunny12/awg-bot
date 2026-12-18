"""Уход записи устройства слота (порт `devices.Lifecycle.device_leaving`; правило — шапка
`slots/api.py`): запись — половина пары переезда, а вторая остаётся (`twin_keep` снимает исходную, `twin_drop` —
двойника) — слот переходит на остающуюся запись; пары нет или уходят обе (откат устройства `devices.discard`) —
строка и ключи слота уходят в той же транзакции записи устройства, без шагов службы хоста; линк и токен бота —
тактом `slots.links` после коммита; номер с хвостом не выдаётся.

Цена ошибки: запись устройства уходит, а строка слота остаётся ссылаться на неё (база отказывает или слот
указывает в пустоту); новый шлюз под тем же номером получает токен бота и линк прежнего (как в 4.2.0); снятие
записи ждёт службу хоста внутри транзакции устройства; финал переезда профилей снимает слот, который уже
переехал на двойника; отказ соседа в той же транзакции оставляет запись устройства, а слот — снятым.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import needs as devices_needs
from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName
from tests5.kit import fake
from tests5.people.devices._make import NEXT

from .._make import FIRST_LINK, TOKEN, link_name, why


def _paired(w, n: int = 1, *, on_twin: bool = False):
    """Слот на записи устройства, у которой в окне переезда есть двойник; `on_twin` — слот уже переехал."""
    d = w.admin_device(f"Pi{n}")
    w.usable_slot(n, d)
    w.wires.window()
    twin = w.devices.twin_add(d, IfName(NEXT))
    if on_twin:
        w.slots.device_put(n, twin)
    w.trail.clear()
    return d, twin


def test_both_records_leaving_take_the_slot_row_in_the_same_transaction(w):
    d, twin = _paired(w)
    assert w.devices.discard(d) is True
    with pytest.raises(ApiError) as e:
        w.slots.get(1)
    assert why(e) == ("failed", m.NO_SLOT)
    assert w.slots.list() == [] and w.slots.by_device(twin) is None and w.slots.by_device(d) is None


def test_a_record_without_a_pair_leaving_takes_the_slot_row(w):
    d = w.admin_device("Pi1")
    w.usable_slot(1, d)
    w.trail.clear()
    assert w.devices.discard(d) is True
    assert w.slots.list() == []


def test_the_leaving_record_touches_neither_the_host_nor_the_traffic_port(w):
    """В транзакции записи устройства шагов службы хоста нет, а `Traffic.release` не зовётся: отказ ему
    некуда вернуть — запись уже уходит. Историю номера маршрутизация стирает в этой же транзакции
    (`Traffic.forget`), трафик уводит её такт по коммиту."""
    d, _ = _paired(w)
    w.devices.discard(d)
    assert w.trail.names() == ["traffic.forget"], f"уход записи звал {w.trail.names()}"


def test_the_leaving_record_emits_no_event(w):
    d, _ = _paired(w)
    w.devices.discard(d)
    assert w.events("slots").kinds() == []


def test_the_other_slot_stays(w):
    d, _ = _paired(w, 1)
    other = w.admin_device("Pi2")
    w.usable_slot(2, other)
    w.devices.discard(d)
    assert [s.id for s in w.slots.list()] == [2]
    assert w.slots.get(2).device == other


def test_the_final_of_the_window_moves_the_slot_onto_the_twin(w):
    """`twin_keep`: исходная запись уходит, двойник остаётся — шлюз тот же, слот переходит на двойника (иначе
    двойник с признаком шлюза остался бы без слота и его нельзя было бы снять)."""
    d, twin = _paired(w)
    assert w.devices.twin_keep(d) is True
    assert w.slots.get(1).device == twin and w.slots.by_device(twin) == 1
    assert w.trail.names() == [] and w.events("slots").kinds() == []


def test_cancelling_the_window_moves_a_slot_on_the_twin_back(w):
    """Слот уже на двойнике, окно отменили (`twin_drop`): двойник уходит, слот — на остающуюся исходную запись."""
    d, twin = _paired(w, on_twin=True)
    assert w.devices.twin_drop(d) is True
    assert w.slots.get(1).device == d and w.slots.by_device(d) == 1


def test_a_slot_already_on_the_twin_stays_when_the_original_leaves(w):
    """`migration` переносит слот на двойника (`device_put`) раньше, чем уходит прежняя запись."""
    d, twin = _paired(w, on_twin=True)
    w.devices.twin_keep(d)
    assert w.slots.get(1).device == twin
    assert w.slots.by_device(twin) == 1
    assert w.trail.names() == []


def test_cancelling_the_window_drops_the_twin_and_keeps_the_slot(w):
    """Двойник окна переезда — не устройство слота: его уход слот не трогает."""
    d, twin = _paired(w)
    assert w.devices.twin_drop(d) is True
    assert w.slots.get(1).device == d
    assert w.slots.by_device(d) == 1 and w.trail.names() == []


def test_a_failing_neighbour_rolls_the_slot_back_with_the_record(make):
    """Исполнения `Lifecycle` — одна транзакция: сбой соседа выше слотов откатывает и строку слота."""
    bad = fake(devices_needs.Lifecycle, "routing.Lifecycle")
    bad.answer("device_born", None)
    bad.answer("device_moved", None)
    bad.raises("device_leaving", RuntimeError("DUMMY: сосед не убрал своё"))
    w = make(lifecycle=(bad,))
    d, _ = _paired(w)
    with pytest.raises(Exception):
        w.devices.twin_keep(d)
    assert w.slots.get(1).device == d, "запись устройства осталась, а слот снят"
    assert len(w.devices.pair(d)) == 2


def test_a_rolled_back_leaving_does_not_count_the_record_as_gone(make):
    """Уход исходной записи прошёл у слотов, но транзакцию откатил сосед выше: запись жива. Позже уходит двойник,
    на котором стоит слот, — слот переходит на живую исходную запись, а не снимается как «обе ушли»."""
    after = fake(devices_needs.Lifecycle, "routing.Lifecycle")
    after.answer("device_born", None)
    after.answer("device_moved", None)
    after.raises("device_leaving", RuntimeError("DUMMY: сосед не убрал своё"))
    w = make(lifecycle=(after,))
    d, twin = _paired(w, on_twin=True)
    with pytest.raises(Exception):
        w.devices.twin_keep(d)
    assert w.slots.get(1).device == twin and len(w.devices.pair(d)) == 2
    after.reset("device_leaving").answer("device_leaving", None)
    assert w.devices.twin_drop(d) is True
    assert w.slots.get(1).device == d, "откатившийся уход исходной записи снял слот вместо перевода на неё"
    assert w.slots.by_device(d) == 1


def test_a_new_device_born_or_moved_changes_no_slot(w):
    """`device_born`, `device_moved` — слотам ничего: запись устройства им в эти минуты не нужна."""
    d = w.admin_device("Pi")
    w.usable_slot(1, d)
    w.trail.clear()
    before = w.slots.list()
    w.admin_device("Phone")
    assert w.slots.list() == before and w.trail.names() == []


# ── хвост: линк и токен — тактом после коммита ───────────────────────────────

def test_the_tail_of_a_second_slot_is_its_link_and_token_and_the_tick_takes_them(w):
    w.usable_slot(1)
    d, _ = _paired(w, 2)
    w.token_put(2, TOKEN)
    w.devices.discard(d)
    w.trail.clear()
    w.tick("slots.links")
    steps = [(n, a["link"].iface) for _, n, a in w.trail.calls
             if n in ("link.slot_reset", "link.slot_rollback", "link.slot_join", "link.slot_rekey")]
    assert steps == [("link.slot_rollback", link_name(2))], "линк ушедшего шлюза не снят или тронут чужой"
    assert w.slots.bot(2).token is False, "токен бота ушедшего шлюза остался в секретах"


def test_the_tail_of_the_first_slot_keeps_the_base_link_on_new_keys(w):
    d, _ = _paired(w, 1)
    w.token_put(1, TOKEN)
    w.devices.discard(d)
    w.trail.clear()
    w.tick("slots.links")
    steps = [(n, a["link"].iface) for _, n, a in w.trail.calls
             if n in ("link.slot_reset", "link.slot_rollback", "link.slot_join", "link.slot_rekey")]
    assert steps == [("link.slot_reset", FIRST_LINK)], "линк обвязки снят вместо смены ключей"
    assert w.slots.bot(1).token is False


def test_a_number_with_a_tail_is_not_given_until_the_tick_takes_it(make):
    # три места: при двух (умолчание) номер с хвостом — последний, и `join_peek` отказал бы `limit`, а не назвал другой
    w = make(settings={"app.routing.gateways_max": 3, "app.routing.link_ports": [443, 8443, 9443],
                       "app.routing.link_cidrs": ["10.99.99.0/30", "10.99.99.4/30", "10.99.99.8/30"]})
    w.usable_slot(1)
    d, _ = _paired(w, 2)
    w.devices.discard(d)
    assert w.slots.join_peek().slot != 2, "номер с линком прежнего шлюза выдан новому"
    w.tick("slots.links")
    assert w.slots.join_peek().slot == 2, "хвост убран, а номер не освободился"


def test_the_tail_tick_twice_does_nothing_more(w):
    w.usable_slot(1)
    d, _ = _paired(w, 2)
    w.devices.discard(d)
    w.tick("slots.links")
    w.trail.clear()
    w.tick("slots.links")
    assert not [n for n in w.trail.names("core") if n in ("link.slot_rollback", "link.slot_reset")], \
        "повтор такта снова снимал линк"


def test_a_record_leaving_alone_takes_the_routing_history_of_its_slot_in_the_same_transaction(w):
    """Трафик со слота уводит такт маршрутизации по коммиту; история номера уходит вместе со строкой слота."""
    d = w.admin_device("Pi1")
    w.usable_slot(1, d)
    w.trail.clear()
    w.devices.discard(d)
    assert w.trail.of("traffic.forget") == [{"slot": 1}]
    assert w.trail.of("traffic.release") == [] and w.trail.names("core") == []
