"""Снятие слота (`remove`): что уходит вместе со слотом и кто убирает — трафик уводит маршрутизация портом
`Traffic.release`, линк — служба хоста (первого слота — на новые ключи, прочих — снят), строку, ключи, заявку — слоты, признак «устройство — шлюз» — `devices.gateway_put(device, False)`.

Цена ошибки: слот снимается, пока через него идёт трафик (пользователи с VPN-транзитом теряют связь), или
снимается при отказе маршрутизации; линк первого слота (линк обвязки) снимается целиком и доступ через шлюзы
ломается у всех; при отказе службы хоста строка уходит, а линк остаётся висеть без слота; устройство остаётся «шлюзом» и его нельзя удалить.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from .._make import FIRST_LINK, link_name, why
from ..join._make import tx_open


def _two(w):
    d1, d2 = w.admin_device("Pi1"), w.admin_device("Pi2")
    w.usable_slot(1, d1)
    w.usable_slot(2, d2)
    return d1, d2


def test_removing_a_slot_answers_its_device_and_name(w, monkeypatch):
    from awgbot.agent.kernel.secretfile import EnvFile

    def forbidden(*args, **kwargs):
        pytest.fail("снятие слота обратилось к файлу секретов")

    for name in ("get", "items", "put", "drop"):
        monkeypatch.setattr(EnvFile, name, forbidden)
    _, d2 = _two(w)
    with w.admin_acts():
        got = w.slots.remove(2)
    assert got == m.Removed(device=d2, name="Pi2")
    assert vars(got) == {"device": d2, "name": "Pi2"}


def test_the_traffic_is_released_before_the_link_is_taken(w):
    """Порт — не `wake`: итог маршрутизации нужен до снятия линка."""
    _two(w)
    with w.admin_acts():
        w.slots.remove(2)
    assert w.trail.of("traffic.release") == [{"slot": 2}]
    assert w.trail.index("traffic.release") < w.trail.index("link.slot_rollback"), \
        "линк снят раньше, чем маршрутизация увела трафик"


def test_a_slot_other_than_the_first_takes_its_link_down(w):
    _two(w)
    with w.admin_acts():
        w.slots.remove(2)
    links = [(n, a["link"].iface) for _, n, a in w.trail.calls
             if n in ("link.slot_reset", "link.slot_rollback", "link.slot_join", "link.slot_rekey")]
    assert links == [("link.slot_rollback", link_name(2))], "линк второго слота не снят или тронут чужой"


def test_the_first_slot_keeps_its_link_on_new_keys(w):
    """Линк первого слота — линк обвязки маршрутизации: остаётся, прежнее устройство от него отрезано."""
    _two(w)
    with w.admin_acts():
        w.slots.remove(1)
    steps = [(n, a["link"].iface) for _, n, a in w.trail.calls
             if n in ("link.slot_reset", "link.slot_rollback", "link.slot_join", "link.slot_rekey")]
    assert steps == [("link.slot_reset", FIRST_LINK)], "линк обвязки снят вместо смены ключей"


def test_the_row_goes_and_the_device_is_no_longer_a_gateway(w):
    d1, d2 = _two(w)
    with w.admin_acts():
        w.slots.remove(2)
    assert [s.id for s in w.slots.list()] == [1]
    with pytest.raises(ApiError) as e:
        w.slots.get(2)
    assert why(e) == ("failed", m.NO_SLOT)
    assert w.slots.by_device(d2) is None
    assert w.devices.get(d2).gateway is False, "устройство снятого слота осталось шлюзом"
    assert w.devices.get(d1).gateway is True, "снят признак у чужого устройства"


def test_a_refused_traffic_move_keeps_the_slot_and_touches_no_link(w):
    d1, d2 = _two(w)
    w.up.fail("traffic.release", ApiError("failed", {"why": "no_live"}))
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.remove(2)
    assert why(e) == ("failed", m.SWITCH)
    assert [s.id for s in w.slots.list()] == [1, 2], "слот снят при неудавшейся перекладке трафика"
    assert not [n for n in w.trail.names("core") if n.startswith("link.")], "линк тронут без перекладки трафика"
    assert w.devices.get(d2).gateway is True


def test_a_refused_link_step_keeps_the_slot(w):
    _, d2 = _two(w)
    w.host_refuse("link.slot_rollback", "failed", why="exit", detail="DUMMY")
    with w.admin_acts():
        e = refused(w.slots.remove, 2)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "link.slot_rollback")
    assert [s.id for s in w.slots.list()] == [1, 2], "строка ушла, а линк остался висеть без слота"
    assert w.devices.get(d2).gateway is True


def test_a_busy_host_keeps_the_slot(w):
    _two(w)
    w.host_refuse("link.slot_reset", "busy", why="lock")
    with w.admin_acts():
        e = refused(w.slots.remove, 1)
    assert e.name == "unavailable" and e.data.get("code") == "busy"
    assert [s.id for s in w.slots.list()] == [1, 2]


def test_removing_a_missing_slot_is_refused_and_touches_nothing(w):
    _two(w)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.remove(5)
    assert why(e) == ("failed", m.NO_SLOT)
    assert w.trail.names() == [], "отказ «слота нет» позвал маршрутизацию или службу хоста"


def test_removing_twice_is_refused_the_second_time(w):
    _two(w)
    with w.admin_acts():
        w.slots.remove(2)
        w.trail.clear()
        with pytest.raises(ApiError) as e:
            w.slots.remove(2)
    assert why(e) == ("failed", m.NO_SLOT)
    assert w.trail.names() == [], "повтор снятия снова звал порт или службу хоста"


def test_removing_a_slot_emits_no_event(w):
    """О снятом слоте верхние узнают своими тактами по коммиту; администратор видит итог сам."""
    _two(w)
    with w.admin_acts():
        w.slots.remove(2)
    assert w.events("slots").kinds() == []


def test_the_freed_number_is_given_again(w):
    """Номер снятого слота без хвоста (линк снят) — следующей команде подключения."""
    _two(w)
    with w.admin_acts():
        w.slots.remove(2)
    assert w.slots.join_peek().slot == 2


def test_the_routing_history_of_the_number_goes_with_the_row_after_the_link_steps(w):
    """Номер свободен для следующего шлюза с фиксацией снятия: история слота у маршрутизации уходит в ней же."""
    _two(w)
    with w.admin_acts():
        w.slots.remove(2)
    assert w.trail.of("traffic.forget") == [{"slot": 2}]
    assert w.trail.index("link.slot_rollback") < w.trail.index("traffic.forget")


def test_the_routing_history_goes_in_the_transaction_of_the_removal(w):
    _two(w)
    opened: list[bool] = []
    w.up.set("traffic.forget", lambda slot: opened.append(tx_open(w)))
    with w.admin_acts():
        w.slots.remove(2)
    assert opened == [True], "история номера стёрта отдельной фиксацией"


def test_a_refused_traffic_move_keeps_the_routing_history(w):
    _two(w)
    w.up.fail("traffic.release", ApiError("failed", {"why": "no_live"}))
    with w.admin_acts():
        with pytest.raises(ApiError):
            w.slots.remove(2)
    assert w.trail.of("traffic.forget") == []


def test_the_slot_list_reads_inside_a_write_transaction(w):
    """Такт маршрутизации сверяет состав слотов в своей транзакции записи — чтение не отказывает и видит её."""
    _two(w)
    with w.kernel.tx(immediate=True):
        assert [s.id for s in w.slots.list()] == [1, 2]
