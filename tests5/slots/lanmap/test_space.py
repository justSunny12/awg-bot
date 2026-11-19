"""Пространство адресов в туннеле (`lan_space`, `lan`.space), адреса в туннеле подсетей слота (`lan`.twins) и сети
для конфигов устройств администратора (`lan_twins`, порт `configs.Lan` — пространство целиком: выданный конфиг не
перевыпускается после правки подсетей и прихода шлюзов): схема детерминирована номером слота и подсетью, не
сдвигается от добавления и снятия других шлюзов, пятнадцать слотов не доходят до служебного /16; негодное
пространство выключает адреса в туннеле целиком, а не наполовину; подсети, лежащие в строке слота вне таблицы,
называются (`Space.issues`).

Цена ошибки: адрес в туннеле сети за шлюзом зависит от порядка заведения слотов — после снятия одного шлюза у
других сдвигаются адреса, и конфиги всех устройств администратора устаревают; пространство поверх подсети
пользователей — сервер переводит адреса собственных пользователей; половина пространства работает, половина нет;
адреса в туннеле при выключенном пространстве уезжают в конфиг устройства администратора; подсеть до 3.3.0 внутри
пространства молча не видна.
"""
from __future__ import annotations

import pytest

from awgbot.agent.resolver.model import Admin
from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4

from .._make import slots_lan, why
from ._make import SPACE, prefix, twin


def _twins(w) -> set[str]:
    """Сети конфигу устройства администратора."""
    return {str(n) for n in w.slots.lan_twins()}


def _pairs(w, n: int) -> list[tuple[str, str]]:
    """Подсети слота `n` и их адреса в туннеле."""
    return [(str(t.real), str(t.twin)) for t in w.slots.lan(n).twins]


def _all(w) -> set[str]:
    """Адреса в туннеле подсетей всех слотов."""
    return {t for s in w.slots.list() for _r, t in _pairs(w, s.id)}


# ── пространство ─────────────────────────────────────────────────────────────

def test_the_default_space_works(w):
    w.usable_slot(1)
    assert w.slots.lan_space() == SPACE
    sp = w.slots.lan(1).space
    assert (sp.problem, sp.table_error, sp.issues) == (None, "", [])


def test_another_good_space_moves_every_prefix(make):
    w = make(settings={"app.routing.lan_space": "10.32.0.0/12"})
    w.usable_slot(2, lan=["192.168.1.0/24"])
    assert w.slots.lan_space() == "10.32.0.0/12"
    assert _twins(w) == {"10.32.0.0/12"}
    assert _all(w) == {twin(2, "192.168.1.0/24", "10.32.0.0/12")} == {"10.33.1.0/24"}


@pytest.mark.parametrize("space", ["10.240.0.0/16", "10.0.0.0/8", "100.64.0.0/12", "10.240.0.1/12", "garbage"])
def test_a_space_not_in_form_turns_the_tunnel_addresses_off(make, space):
    w = make(settings={"app.routing.lan_space": space})
    w.usable_slot(1, lan=["192.168.1.0/24"])
    assert w.slots.lan_space() is None, f"негодное пространство {space} в работе"
    assert w.slots.lan(1).space.problem == "format"
    assert w.slots.lan_twins() == [], "адреса в туннеле при выключенном пространстве"


def test_a_space_over_the_users_subnet_turns_everything_off(make):
    """10.0.0.0/12 задевает подсеть пользователей 10.8.0.0/24 — ни одного адреса в туннеле, а не половина."""
    w = make(settings={"app.routing.lan_space": "10.0.0.0/12"})
    w.low.admin_resolver = Admin(addr=Addr4("10.20.0.1"), installed=True, serving=True)
    w.usable_slot(1, lan=["192.168.1.0/24"])
    w.usable_slot(2, lan=["192.168.2.0/24"])
    assert w.slots.lan_space() is None
    assert w.slots.lan(1).space.problem == "users"
    assert w.slots.lan(2).space.problem == "users", "проблема пространства видна не у всех слотов"
    assert w.slots.lan_twins() == []
    assert w.slots.lan(1).twins == [], "карточка слота показывает адреса выключенного пространства"


def test_a_space_over_a_link_subnet_turns_everything_off(make):
    """10.96.0.0/12 накрывает подсети линков 10.99.99.0/30 и 10.99.99.4/30."""
    w = make(settings={"app.routing.lan_space": "10.96.0.0/12"})
    w.usable_slot(1, lan=["192.168.1.0/24"])
    assert w.slots.lan_space() is None
    assert w.slots.lan(1).space.problem == "links"
    assert w.slots.lan_twins() == []


def test_the_admin_resolver_inside_the_space_outside_its_service_16_turns_everything_off(w):
    w.low.admin_resolver = Admin(addr=Addr4("10.240.0.53"), installed=True, serving=True)
    w.usable_slot(1, lan=["192.168.1.0/24"])
    assert w.slots.lan_space() is None
    assert w.slots.lan(1).space.problem == "service"
    assert w.slots.lan_twins() == []


@pytest.mark.parametrize("mark", [1 << 4, (1 << 4) | 1, 1 << 29, 1 << 30])
def test_a_routing_mark_over_a_slot_mark_turns_everything_off(w, mark):
    """Как в 4.2.0: метка условной маршрутизации задевает бит метки слота (здесь — слота 4) или виртуального слота
    (29, 30) — пакет к адресу в туннеле ушёл бы не в тот линк: адреса в туннеле выключены целиком, с причиной."""
    w.up.set("traffic.mark", mark)
    w.usable_slot(4, lan=["192.168.1.0/24"])
    assert w.slots.lan_space() is None
    assert w.slots.lan(4).space.problem == "mark"
    assert w.slots.lan_twins() == []


def test_a_routing_mark_off_the_slot_marks_is_fine(w):
    """Бит слота, которого нет, свободен: метка 1 << 5 при слоте 4 адресам не мешает (проверка — по живым слотам)."""
    w.up.set("traffic.mark", 1 << 5)
    w.usable_slot(4, lan=["192.168.1.0/24"])
    assert w.slots.lan_space() == SPACE and w.slots.lan(4).space.problem is None


def test_the_admin_resolver_in_the_service_16_is_fine(w):
    w.low.admin_resolver = Admin(addr=Addr4("10.255.53.53"), installed=True, serving=True)
    w.usable_slot(1, lan=["192.168.1.0/24"])
    assert w.slots.lan_space() == SPACE
    assert w.slots.lan(1).space.problem is None


def test_the_configs_port_gets_nothing_while_the_space_is_off(make):
    """Порт `configs.Lan` — над `lan_twins`: конфиг устройства администратора не получает адресов выключенного
    пространства."""
    w = make(settings={"app.routing.lan_space": "10.0.0.0/12"})
    w.usable_slot(1, lan=["192.168.1.0/24"])
    assert slots_lan(w.slots).nets() == []


# ── адреса в туннеле ─────────────────────────────────────────────────────────

def test_the_admin_devices_get_the_whole_space_that_covers_every_twin(w):
    w.usable_slot(1, lan=["192.168.1.0/24", "172.16.5.0/24"])
    w.usable_slot(2, lan=["192.168.1.0/24", "192.168.68.0/22"])
    assert _all(w) == {"10.240.1.0/24", "10.240.5.0/24", "10.241.1.0/24", "10.241.68.0/22"}
    assert _twins(w) == {SPACE}, "конфигу устройства администратора ушло не пространство целиком"
    assert {str(n) for n in slots_lan(w.slots).nets()} == {SPACE}, "порт конфигов расходится с lan_twins"


def test_the_admin_device_nets_do_not_change_with_subnets_and_gateways(w):
    """Выданный конфиг устройства администратора переживает правку подсетей и новый шлюз без повторной выдачи."""
    assert _twins(w) == {SPACE}, "без слотов пространство не отдано"
    w.usable_slot(1, lan=["192.168.1.0/24"])
    with w.admin_acts():
        w.slots.lan_nets(1, "192.168.7.0/24 172.16.9.0/24")
    w.usable_slot(2, lan=["192.168.2.0/24"])
    assert _twins(w) == {SPACE}


def test_the_lan_read_pairs_each_subnet_with_its_twin(w):
    w.usable_slot(2, lan=["192.168.1.0/24", "10.0.0.0/16"])
    got = w.slots.lan(2)
    assert got.slot == 2 and got.nets == ["192.168.1.0/24", "10.0.0.0/16"]
    assert [(t.real, t.twin) for t in got.twins] == [("192.168.1.0/24", "10.241.1.0/24")], \
        "/16 слота, накрывающая адрес уже взятой подсети, получила адрес в туннеле"
    w.usable_slot(3, lan=["10.0.0.0/16", "172.16.4.0/23"])
    assert _pairs(w, 3) == [("10.0.0.0/16", "10.242.0.0/16")], "/16 — адрес в туннеле весь префикс слота"
    w.usable_slot(4, lan=["172.16.4.0/23", "192.168.9.0/24"])
    assert _pairs(w, 4) == [("172.16.4.0/23", "10.243.4.0/23"), ("192.168.9.0/24", "10.243.9.0/24")]


def test_a_slot_without_subnets_has_no_twins(w):
    w.usable_slot(1)
    w.usable_slot(2, lan=["192.168.1.0/24"])
    assert _all(w) == {twin(2, "192.168.1.0/24")}
    assert w.slots.lan(1).twins == []


def test_the_twin_of_a_slot_does_not_move_when_another_slot_comes(w):
    w.usable_slot(2, lan=["192.168.1.0/24"])
    before = w.slots.lan(2).twins
    w.usable_slot(1, lan=["192.168.1.0/24"])
    w.usable_slot(3, lan=["192.168.1.0/24"])
    assert w.slots.lan(2).twins == before, "адрес в туннеле сдвинулся от нового шлюза"


def test_the_twin_of_a_slot_does_not_move_when_another_slot_goes(w):
    w.usable_slot(1, lan=["192.168.1.0/24"])
    w.usable_slot(2, lan=["192.168.1.0/24"])
    before = w.slots.lan(2).twins
    with w.admin_acts():
        w.slots.remove(1)
    assert w.slots.lan(2).twins == before, "снятие соседа сдвинуло адреса в туннеле"
    assert _all(w) == {twin(2, "192.168.1.0/24")}, "адреса снятого слота остались"


def test_fifteen_slots_take_fifteen_prefixes_and_never_the_service_16(make):
    w = make(settings={"app.routing.gateways_max": 15})
    for n in range(1, 16):
        w.usable_slot(n, lan=["192.168.1.0/24"])
    got = _all(w)
    assert got == {twin(n, "192.168.1.0/24") for n in range(1, 16)}
    assert "10.254.1.0/24" in got and not any(t.startswith("10.255.") for t in got), \
        "адрес в туннеле попал в служебный /16"
    assert w.slots.can_add().ok is False


def test_a_slot_of_another_line_keeps_its_twins(w):
    """Конфиг устройства администратора не перевыпускается из-за состояния шлюза (II.12)."""
    w.usable_slot(1, lan=["192.168.1.0/24"])
    w.transfer_slot(2, lan=["192.168.2.0/24"])
    assert _pairs(w, 2) == [("192.168.2.0/24", twin(2, "192.168.2.0/24"))]
    assert _twins(w) == {SPACE}


# ── подсети в строке слота вне таблицы ───────────────────────────────────────

def test_a_stored_subnet_inside_the_space_is_named_and_left_out(w):
    """Подсеть, записанная до проверок (перенос с 4.2.x), внутри пространства: в туннеле её нет, карточка говорит."""
    w.transfer_slot(1, lan=["192.168.1.0/24", "10.241.0.0/24"])
    sp = w.slots.lan(1).space
    assert [(i.kind, i.net) for i in sp.issues] == [("reserved", "10.241.0.0/24")]
    assert _all(w) == {twin(1, "192.168.1.0/24")}, "подсеть в пространстве получила адрес в туннеле"


def test_a_stored_subnet_over_the_prefix_of_a_transit_neighbour_blocks_the_link(w):
    """На шлюзе она пересеклась бы с адресами соседа в его AllowedIPs: конфиг линка не соберётся."""
    w.usable_slot(1, lan=["192.168.1.0/24", "10.241.0.0/24"], lan_mode=True)
    w.usable_slot(2, lan=["192.168.2.0/24"], lan_mode=True)
    [issue] = w.slots.lan(1).space.issues
    assert (issue.kind, issue.net, issue.blocks_link) == ("reserved", "10.241.0.0/24", True)


def test_a_stored_subnet_over_the_prefix_of_a_neighbour_without_transit_does_not_block_the_link(w):
    w.usable_slot(1, lan=["192.168.1.0/24", "10.241.0.0/24"], lan_mode=True)
    w.usable_slot(2, lan=["192.168.2.0/24"], lan_mode=False)
    [issue] = w.slots.lan(1).space.issues
    assert issue.blocks_link is False


def test_a_stored_subnet_wider_than_16_is_named(w):
    w.transfer_slot(1, lan=["192.168.1.0/24", "172.16.0.0/15"])
    assert [(i.kind, i.net) for i in w.slots.lan(1).space.issues] == [("wide", "172.16.0.0/15")]
    assert _all(w) == {twin(1, "192.168.1.0/24")}


def test_stored_subnets_with_one_twin_keep_the_first(w):
    w.transfer_slot(1, lan=["192.168.1.0/24", "10.10.1.0/24"])
    [issue] = w.slots.lan(1).space.issues
    assert (issue.kind, issue.net, issue.other) == ("overlap", "10.10.1.0/24", "192.168.1.0/24")
    assert (issue.twin, issue.other_twin) == (twin(1, "10.10.1.0/24"), twin(1, "192.168.1.0/24"))
    assert _all(w) == {twin(1, "192.168.1.0/24")}, "две подсети слота на одном адресе в туннеле"


def test_the_lan_of_a_missing_slot_is_refused(w):
    with pytest.raises(ApiError) as e:
        w.slots.lan(3)
    assert why(e) == ("failed", m.NO_SLOT)


def test_prefix_helper_matches_the_twin_helper():
    assert twin(3, "192.168.0.0/16") == prefix(3)
