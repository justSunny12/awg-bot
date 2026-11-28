"""Таблица адресов в туннеле на хосте — такт `slots.lanmap` и `route.lanmap_put`: образ целиком (записи
«слот, линк, настоящая, двойник», пространство, префиксы слотов); тот же образ при стоящей таблице — хост не
трогается, таблицу сняли — ставится заново; отказ и молчание службы хоста называются в `Lan.space.table_error` и
не засчитываются как «стоит»; снятие слота — его записи уходят; такт сверяет и таблицы слотов (порт `Policy.put`).

Цена ошибки: таблица перевыставляется каждые несколько минут без причины (nft на каждом такте); снятую руками или
перезагрузкой таблицу никто не возвращает — сети за шлюзами не видны устройствам администратора; отказ nft не виден
в карточке, а после него такт считает образ стоящим и больше не пробует; снятый шлюз остаётся в таблице и
перехватывает адреса; таблица слота не ставится без РФ-доступа, и зонд резервного слота идёт мимо линка.
"""
from __future__ import annotations

from awgbot.agent.health.model import Boot
from awgbot.agent.kernel.sched import Period

from .._make import moment
from ._make import SPACE, entry, image, lan_puts, policy_slots, prefix, prefixes


def _two(w):
    w.usable_slot(1, lan=["192.168.1.0/24"])
    w.usable_slot(2, lan=["192.168.1.0/24", "192.168.68.0/22"])
    w.trail.clear()


def test_the_lanmap_tick_runs_with_the_monitor_and_wakes_on_peers(w):
    job = w.sched("slots").jobs["slots.lanmap"]
    assert job.when == Period("monitor") or (callable(job.when) and job.when() == Period("monitor")), job.when
    assert "peers" in job.wake, "правка интерфейсов не будит сверку таблицы"


def test_the_tick_puts_the_whole_image(w):
    _two(w)
    w.tick("slots.lanmap")
    puts = lan_puts(w)
    assert len(puts) == 1, f"таблица поставлена {len(puts)} раз за такт"
    assert image(puts[0]) == {entry(1, "192.168.1.0/24"), entry(2, "192.168.1.0/24"),
                              entry(2, "192.168.68.0/22")}
    assert str(puts[0]["space"]) == SPACE
    got = prefixes(puts[0])
    assert got.get(1) == prefix(1) and got.get(2) == prefix(2), f"префиксы слотов не те: {got}"


def test_the_tick_also_puts_the_slot_tables(w):
    """Таблица слота нужна зонду маршрутизации независимо от РФ-доступа."""
    _two(w)
    w.tick("slots.lanmap")
    assert sorted(set(policy_slots(w))) == [1, 2]


def test_the_same_image_on_a_standing_table_leaves_the_host_alone(w):
    _two(w)
    w.tick("slots.lanmap")
    w.trail.clear()
    w.tick("slots.lanmap")
    assert lan_puts(w) == [], "тот же образ перевыставлен"


def test_a_table_gone_from_the_kernel_is_put_again(w):
    _two(w)
    w.tick("slots.lanmap")
    first = image(lan_puts(w)[0])
    w.host_answer("route.lanmap_present", False)
    w.trail.clear()
    w.tick("slots.lanmap")
    puts = lan_puts(w)
    assert len(puts) == 1 and image(puts[0]) == first, "снятую таблицу не вернули тем же образом"


def test_after_a_reboot_the_table_is_checked_again(w):
    """После перезагрузки хоста таблицы в ядре нет: сверка по `health.boot()` возвращает её."""
    _two(w)
    w.tick("slots.lanmap")
    w.low.boot = Boot(id="boot-2", at=moment(w.clock.now()))
    w.host_answer("route.lanmap_present", False)
    w.trail.clear()
    w.tick("slots.lanmap")
    assert len(lan_puts(w)) == 1


def test_a_refused_table_is_named_and_put_again_next_tick(w):
    _two(w)
    w.host_refuse("route.lanmap_put", "failed", why="exit", detail="DUMMY nft: syntax error")
    w.tick("slots.lanmap")
    assert w.slots.lan(1).space.table_error != "", "отказ установки таблицы не назван в карточке"
    w.host_heal("route.lanmap_put")
    w.trail.clear()
    w.tick("slots.lanmap")
    assert len(lan_puts(w)) == 1, "после отказа тот же образ засчитан как стоящий"
    assert w.slots.lan(1).space.table_error == "", "отказ остался после удачной установки"
    assert w.slots.lan(2).space.table_error == ""


def test_a_silent_host_is_named_too(w):
    """Служба хоста не ответила (`unavailable`) — не «таблица стоит»: отказ в карточке, повтор следующим тактом."""
    _two(w)
    w.host_refuse("route.lanmap_put", "unavailable", why="socket")
    w.tick("slots.lanmap")
    assert w.slots.lan(1).space.table_error != ""
    w.host_heal("route.lanmap_put")
    w.trail.clear()
    w.tick("slots.lanmap")
    assert len(lan_puts(w)) == 1


def test_a_busy_host_is_tried_again(w):
    _two(w)
    w.host_refuse("route.lanmap_put", "busy", why="lock")
    w.tick("slots.lanmap")
    w.host_heal("route.lanmap_put")
    w.trail.clear()
    w.tick("slots.lanmap")
    assert len(lan_puts(w)) == 1, "занятость службы хоста засчитана как поставленная таблица"


def test_a_removed_slot_leaves_the_table(w):
    """Снятие слота или следующий такт (что раньше) ставит образ без его записей."""
    _two(w)
    w.tick("slots.lanmap")
    w.trail.clear()
    with w.admin_acts():
        w.slots.remove(2)
    w.tick("slots.lanmap")
    puts = lan_puts(w)
    assert puts, "образ без снятого слота так и не поставлен"
    assert image(puts[-1]) == {entry(1, "192.168.1.0/24")}, "записи снятого слота остались в таблице"
    assert 2 not in prefixes(puts[-1]), "префикс снятого слота остался в таблице"


def test_a_slot_whose_device_record_left_leaves_the_table(w):
    """Уход записи устройства слота (пары нет или уходят обе — откат устройства `devices.discard`) снимает строку
    слота — следующий образ таблицы без него. Финал переезда (`twin_keep`) слот не снимает: он переходит на
    остающуюся запись пары (шапка `slots/api.py`)."""
    w.usable_slot(1, lan=["192.168.1.0/24"])
    d = w.admin_device("Pi2")
    w.usable_slot(2, d, lan=["192.168.2.0/24"])
    w.tick("slots.lanmap")
    w.devices.discard(d)
    w.trail.clear()
    w.tick("slots.lanmap")
    assert image(lan_puts(w)[-1]) == {entry(1, "192.168.1.0/24")}


def test_a_slot_moved_onto_the_twin_stays_in_the_table(w):
    from awgbot.proto.types import IfName
    from tests5.people.devices._make import NEXT
    w.usable_slot(1, lan=["192.168.1.0/24"])
    d = w.admin_device("Pi2")
    w.usable_slot(2, d, lan=["192.168.2.0/24"])
    w.wires.window()
    w.devices.twin_add(d, IfName(NEXT))
    w.devices.twin_keep(d)
    w.host_answer("route.lanmap_present", False)
    w.trail.clear()
    w.tick("slots.lanmap")
    assert image(lan_puts(w)[-1]) == {entry(1, "192.168.1.0/24"), entry(2, "192.168.2.0/24")}


def test_an_unread_table_presence_puts_the_image_again(w):
    """Стоит ли таблица, не узнать (`route.lanmap_present` отказал) — не «стоит»: образ ставится заново."""
    _two(w)
    w.tick("slots.lanmap")
    first = image(lan_puts(w)[0])
    w.host_refuse("route.lanmap_present", "unavailable", why="socket")
    w.trail.clear()
    w.tick("slots.lanmap")
    puts = lan_puts(w)
    assert len(puts) == 1 and image(puts[0]) == first, "молчание службы хоста засчитано как стоящая таблица"
    assert w.slots.lan(1).space.table_error == "", "отказ чтения назван отказом установки"


def test_no_subnets_left_takes_the_table_down(w):
    """Записей нет — таблица снимается (тот же вызов с пустым образом), а не остаётся половиной механизма."""
    _two(w)
    w.tick("slots.lanmap")
    w.trail.clear()
    with w.admin_acts():
        w.slots.lan_nets(1, "—")
        w.slots.lan_nets(2, "—")
    w.tick("slots.lanmap")
    puts = lan_puts(w)
    assert puts and image(puts[-1]) == set(), "таблица с записями осталась, когда подсетей нет"


def test_a_space_off_takes_the_table_down(make):
    """Пространство негодно — адресов в туннеле нет вовсе: в таблице ни одной записи."""
    w = make(settings={"app.routing.lan_space": "10.0.0.0/12"})
    w.usable_slot(1, lan=["192.168.1.0/24"])
    w.trail.clear()
    w.tick("slots.lanmap")
    assert all(image(c) == set() for c in lan_puts(w)), "таблица с записями при выключенном пространстве"


def test_a_slot_of_another_line_stays_in_the_table(w):
    """«Голая карточка» держит адреса в туннеле: сети за шлюзом видны, пока он обновляется."""
    w.usable_slot(1, lan=["192.168.1.0/24"])
    w.transfer_slot(2, lan=["192.168.2.0/24"])
    w.trail.clear()
    w.tick("slots.lanmap")
    assert image(lan_puts(w)[-1]) == {entry(1, "192.168.1.0/24"), entry(2, "192.168.2.0/24")}


def test_the_lanmap_tick_runs_first_at_the_start(w):
    """Таблица адресов в туннеле производна от базы: после её смены без агента — ставится на старте."""
    assert w.sched("slots").jobs["slots.lanmap"].at_start is True, "первая сверка таблицы — не на старте агента"
