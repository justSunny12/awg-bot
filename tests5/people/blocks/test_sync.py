"""Сверка ядра с причинами (`blocks.sync`, такт периода `monitor`) и слияние копий (`merge`).

Цена ошибки: после перезапуска службы хоста заблокированное устройство снова в сети; сверка снимает чужие
адреса списка (их поставил не этот модуль) или закрывает линк шлюза; при отказе чтения принятого списка
сверка «открывает» всё, что не прочла; каждый такт лишний раз ходит к службе хоста за ядром; после
восстановления копии устройство теряет причины своего профиля.
"""
from __future__ import annotations

from awgbot.agent.kernel.sched import Period


def _closed_device(w, tg=700, reason="user"):
    p = w.user(tg, f"U{tg}")
    d = w.dev(p)
    w.blocks.device_put(d, reason, True)
    return p, d


def test_sync_puts_back_a_missing_closure(w):
    _, d = _closed_device(w)
    w.drops.accepted_from_outside(())                     # список в ядре потерял адрес мимо модуля
    assert w.blocks.sync() >= 1
    assert w.addr(d) in w.closed()


def test_a_second_sync_has_nothing_to_fix(w):
    _closed_device(w)
    w.blocks.sync()
    assert w.blocks.sync() == 0


def test_an_open_record_in_the_core_is_opened_only_with_prune(w):
    p = w.user(700)
    d = w.dev(p)
    w.drops.accepted_from_outside((w.addr(d),))
    w.blocks.sync(prune=False)
    assert w.addr(d) in w.closed(), "без prune снят адрес"
    assert w.blocks.sync(prune=True) >= 1
    assert w.addr(d) not in w.closed()


def test_addresses_unknown_to_the_base_are_never_touched(w):
    _, d = _closed_device(w)
    w.drops.accepted_from_outside(("203.0.113.7",))
    w.blocks.sync(prune=True)
    assert w.closed() == {w.addr(d), "203.0.113.7"}, "сверка тронула адрес, которого нет в базе"


def test_a_gateway_device_address_is_left_alone(w):
    p = w.user(700)
    d = w.dev(p)
    w.devices.gateway_put(d, True)
    w.drops.accepted_from_outside((w.addr(d),))
    w.blocks.sync(prune=True)
    assert w.addr(d) in w.closed(), "сверка тронула адрес устройства в слоте шлюза"
    w.drops.accepted_from_outside(())
    w.blocks.sync(prune=True)
    assert w.addr(d) not in w.closed()


def test_an_unread_accepted_list_touches_nothing(w):
    """«Не узнать ≠ нет»: принятый список не прочитан — сверка ничего не снимает и не отдаёт."""
    p = w.user(700)
    stale = w.dev(p, "open")
    w.drops.accepted_from_outside((w.addr(stale),))
    before = len(w.drops.puts())
    w.drops.refuse("fw.drop_get")
    assert w.blocks.sync(prune=True) == 0
    assert len(w.drops.puts()) == before and w.addr(stale) in w.drops.addrs, "при непрочитанном списке снят адрес"


def test_the_sync_does_not_read_the_core(w):
    """Расхождение ядра с принятым списком служба хоста чинит сама: сверке читать ядро незачем."""
    _closed_device(w)
    w.blocks.sync(prune=True)
    w.sched("blocks").tick("blocks.sync")
    assert w.drops.host.calls_of("fw.drop_live") == [], "сверка ходит к службе хоста за ядром"


def test_an_unchanged_list_is_not_put_again(w):
    """Тот же список службе хоста не отдаётся — и после перезагрузки хоста её принятый список на месте."""
    _closed_device(w)
    w.blocks.sync()
    before = len(w.drops.puts())
    w.health.reboot()
    assert w.blocks.sync(prune=True) == 0
    assert len(w.drops.puts()) == before


def test_the_monitor_tick_syncs_with_prune(w):
    p = w.user(700)
    d = w.dev(p)
    w.drops.accepted_from_outside((w.addr(d),))
    w.sched("blocks").tick("blocks.sync")
    assert w.addr(d) not in w.closed(), "такт сверки не снимает лишнее"


def test_the_tick_is_on_the_monitor_period_and_not_a_decision_writer(w):
    job = next(j for j in w.layers["blocks"].built.jobs if j.name == "blocks.sync")
    assert job.when == Period("monitor"), "такт сверки не периода monitor"
    assert job.acts == "", "сверка блокировок пропускается, когда действия над хостом запрещены"
    assert job.wake == (), "такт сверки будится коммитом (решение — без wake)"


def test_the_sync_runs_first_at_the_start(w):
    """Базу могли сменить без агента (возврат копии) — список хоста сверяется на старте, а не через период."""
    job = next(j for j in w.layers["blocks"].built.jobs if j.name == "blocks.sync")
    assert job.at_start is True, "первая сверка блокировок — не на старте агента"
