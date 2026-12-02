"""Слот как запись: перечень и порядок, чтение слота, потолок числа слотов, линк обвязки, слот устройства,
предпочтительный слот, подпись, переезд слота на другую запись устройства.

Цена ошибки: соседи (маршрутизация, наборы обновлений) берут слоты в разном порядке и холодный старт
отдаёт трафик не тому шлюзу; предпочтительных становится два; запрос о несуществующем слоте отвечает чужим
слотом или пустым видом вместо отказа; кнопка «подключить шлюз» обещает слот сверх потолка или без порта и
подсети линка; признак «предпочтительный» сам перекладывает трафик мимо маршрутизации; после переезда профилей
слот остаётся на уходящей записи и снимается вместе с ней.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName
from tests5.people.devices._make import NEXT

from .._make import FIRST_LINK, why


# ── перечень и чтение ────────────────────────────────────────────────────────

def test_no_slots_is_an_empty_list(w):
    assert w.slots.list() == []


def test_a_slot_reads_as_its_row_with_device_name_and_link(w):
    d = w.admin_device("Pi")
    w.usable_slot(1, d, label="дача", lan=["192.168.50.0/24", "192.168.60.0/24"], lan_mode=True)
    s = w.slots.get(1)
    assert (s.id, s.device, s.name, s.label, s.link) == (1, d, "Pi", "дача", FIRST_LINK)
    assert (s.preferred, s.lan_mode, s.replacing, s.usable) == (False, True, False, True)
    assert list(s.lan_subnets) == ["192.168.50.0/24", "192.168.60.0/24"]
    assert s.created_at == w.clock.moment()


def test_a_missing_slot_is_refused_by_code(w):
    w.usable_slot(1)
    with pytest.raises(ApiError) as e:
        w.slots.get(2)
    assert why(e) == ("failed", m.NO_SLOT)


def test_the_list_is_by_number_whatever_the_mark(w):
    """Порядок слотов везде один — по номеру: признак «предпочтительный» порядок не меняет."""
    for n in (3, 1, 2):
        w.usable_slot(n, preferred=(n == 2))
    assert [s.id for s in w.slots.list()] == [1, 2, 3]
    with w.admin_acts():
        w.slots.prefer(3)
    assert [s.id for s in w.slots.list()] == [1, 2, 3]


def test_without_a_preferred_the_list_is_by_number(w):
    for n in (2, 1):
        w.usable_slot(n)
    assert [s.id for s in w.slots.list()] == [1, 2]


def test_the_list_and_get_are_the_same_rows(w):
    w.usable_slot(1, label="a")
    w.transfer_slot(2)
    assert w.slots.list() == [w.slots.get(1), w.slots.get(2)]


# ── линк обвязки ─────────────────────────────────────────────────────────────

def test_the_base_link_is_the_setting(w):
    assert w.slots.base_link() == FIRST_LINK


def test_no_base_link_when_the_slots_are_not_set_up(make):
    """Пустая настройка — доступ через шлюзы спит целиком: `None`, а не пустое имя."""
    assert make(settings={"app.routing.gw_interface": ""}).slots.base_link() is None


# ── потолок ──────────────────────────────────────────────────────────────────

def test_one_more_slot_can_be_added_under_the_ceiling(w):
    assert w.slots.can_add() == m.CanAdd(ok=True, why="", max=2)
    w.usable_slot(1)
    assert w.slots.can_add() == m.CanAdd(ok=True, why="", max=2)


def test_at_the_ceiling_no_more_slots(w):
    w.usable_slot(1)
    w.usable_slot(2)
    assert w.slots.can_add() == m.CanAdd(ok=False, why="max", max=2)


def test_the_ceiling_follows_the_setting(make):
    w = make(settings={"app.routing.gateways_max": 1})
    w.usable_slot(1)
    assert w.slots.can_add() == m.CanAdd(ok=False, why="max", max=1)


def test_a_slot_without_a_link_port_cannot_be_added(make):
    w = make(settings={"app.routing.gateways_max": 3})
    w.usable_slot(1)
    w.usable_slot(2)
    got = w.slots.can_add()
    assert (got.ok, got.why, got.max) == (False, "no_port", 3), "третий слот обещан без порта линка"


def test_a_slot_without_a_link_subnet_cannot_be_added(make):
    w = make(settings={"app.routing.gateways_max": 3, "app.routing.link_ports": [443, 8443, 9443]})
    w.usable_slot(1)
    w.usable_slot(2)
    got = w.slots.can_add()
    assert (got.ok, got.why) == (False, "no_cidr"), "третий слот обещан без подсети линка"


def test_nothing_can_be_added_before_the_slots_are_set_up(make):
    w = make(settings={"app.routing.gw_interface": ""})
    got = w.slots.can_add()
    assert (got.ok, got.why) == (False, "not_setup")


# ── слот устройства ──────────────────────────────────────────────────────────

def test_the_slot_of_a_device(w):
    d = w.admin_device("Pi")
    other = w.admin_device("Phone")
    w.usable_slot(1, d)
    assert w.slots.by_device(d) == 1
    assert w.slots.by_device(other) is None, "устройство без слота получило слот"


def test_the_twin_of_a_slot_device_finds_the_slot(w):
    """В окне переезда двойник находит слот оригинала (`by_device`)."""
    d = w.admin_device("Pi")
    w.usable_slot(1, d)
    w.wires.window()
    twin = w.devices.twin_add(d, IfName(NEXT))
    assert w.slots.by_device(twin) == 1


# ── предпочтительный слот и подпись ──────────────────────────────────────────

def test_prefer_marks_one_slot_and_moves_no_traffic(w):
    """Только признак: порт `Traffic` не зовётся."""
    w.usable_slot(1)
    w.usable_slot(2)
    with w.admin_acts():
        w.slots.prefer(2)
    assert [(s.id, s.preferred) for s in w.slots.list()] == [(1, False), (2, True)]
    assert not [n for n in w.trail.names() if n.startswith("traffic.")], "prefer сам двигал трафик"


def test_prefer_moves_the_mark_not_adds_one(w):
    """Предпочтительный — один: новый снимает прежний."""
    w.usable_slot(1, preferred=True)
    w.usable_slot(2)
    with w.admin_acts():
        w.slots.prefer(2)
    assert [s.id for s in w.slots.list() if s.preferred] == [2]


def test_prefer_none_removes_the_mark(w):
    w.usable_slot(1, preferred=True)
    w.usable_slot(2)
    with w.admin_acts():
        w.slots.prefer(None)
    assert not any(s.preferred for s in w.slots.list())
    assert [s.id for s in w.slots.list()] == [1, 2]


def test_prefer_twice_is_the_same(w):
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.prefer(1)
        w.slots.prefer(1)
    assert w.slots.get(1).preferred is True


def test_prefer_and_label_of_a_missing_slot_are_refused(w):
    w.usable_slot(1)
    with w.admin_acts():
        for call in (lambda: w.slots.prefer(5), lambda: w.slots.label(5, "x")):
            with pytest.raises(ApiError) as e:
                call()
            assert why(e) == ("failed", m.NO_SLOT)
    assert w.slots.get(1).preferred is False


def test_a_label_is_written_and_an_empty_one_removes_it(w):
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.label(1, "дача")
        assert w.slots.get(1).label == "дача"
        w.slots.label(1, "")
    assert w.slots.get(1).label == ""


def test_a_label_touches_only_its_slot(w):
    w.usable_slot(1, label="a")
    w.usable_slot(2, label="b")
    with w.admin_acts():
        w.slots.label(2, "c")
    assert [s.label for s in w.slots.list()] == ["a", "c"]


# ── переезд слота на другую запись ───────────────────────────────────────────

def test_device_put_moves_the_slot_to_the_twin(w):
    """Двойник окна переезда стал оригиналом: слот теперь на нём (зовёт `migration`)."""
    d = w.admin_device("Pi")
    w.usable_slot(1, d)
    w.wires.window()
    twin = w.devices.twin_add(d, IfName(NEXT))
    w.slots.device_put(1, twin)
    assert w.slots.get(1).device == twin
    assert w.slots.by_device(twin) == 1
    assert w.devices.get(twin).gateway is True


def test_device_put_of_a_missing_slot_is_refused(w):
    d = w.admin_device("Pi")
    with pytest.raises(ApiError) as e:
        w.slots.device_put(3, d)
    assert why(e) == ("failed", m.NO_SLOT)
    assert w.devices.get(d).gateway is False, "устройство стало шлюзом без слота"

