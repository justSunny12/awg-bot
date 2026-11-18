"""Сверка ядра с причинами (`blocks.sync`, такт периода `monitor`) и слияние копий (`merge`).

Цена ошибки: после перезапуска службы хоста или перезагрузки заблокированное устройство снова в сети;
сверка снимает чужие адреса списка (их поставил не этот модуль) или закрывает линк шлюза; при отказе
чтения ядра сверка «открывает» всё, что не прочла; под следованием за вторым сервером пары действуют
не его блокировки; после восстановления копии устройство теряет причины своего профиля.
"""
from __future__ import annotations

from awgbot.agent.kernel.sched import Period

from ._make import following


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


def test_an_unread_core_only_adds(w):
    """«Не узнать ≠ нет»: ядро не прочитано — снимать нечего, только наложить."""
    p = w.user(700)
    stale = w.dev(p, "open")
    closed = w.dev(p, "closed")
    w.blocks.device_put(closed, "user", True)
    w.drops.accepted_from_outside((w.addr(stale),))
    w.drops.live = (w.addr(stale),)
    w.drops.refuse("fw.drop_live")
    w.blocks.sync(prune=True)
    assert w.addr(stale) in w.drops.addrs, "при непрочитанном ядре снят адрес"
    assert w.addr(closed) in w.drops.addrs


def test_after_a_reboot_the_whole_list_is_put_again(w):
    _, d = _closed_device(w)
    w.blocks.sync()
    before = len(w.drops.puts())
    w.health.reboot()                                     # служба хоста подняла принятый список — он на месте
    w.blocks.sync()
    after = w.drops.puts()[before:]
    assert after and w.addr(d) in after[-1]["addrs"], "после перезагрузки список не поставлен заново целиком"
    assert w.closed() == {w.addr(d)}


def test_under_following_the_holder_list_rules(make):
    w = make(following=following(["192.0.2.3"]))
    p = w.user(700)
    a, b = w.dev(p, "a"), w.dev(p, "b")
    w.blocks.device_put(a, "user", True)
    w.blocks.sync(prune=True)
    assert w.addr(b) in w.closed(), "под следованием действуют не блокировки держателя данных"
    assert w.addr(a) not in w.closed(), "под следованием наложена своя блокировка поверх списка держателя"


def test_the_monitor_tick_syncs_with_prune(w):
    p = w.user(700)
    d = w.dev(p)
    w.drops.accepted_from_outside((w.addr(d),))
    w.sched("blocks").tick("blocks.sync")
    assert w.addr(d) not in w.closed(), "такт сверки не снимает лишнее"


def test_the_tick_is_on_the_monitor_period_and_not_a_decision_writer(w):
    job = next(j for j in w.layers["blocks"].built.jobs if j.name == "blocks.sync")
    assert job.when == Period("monitor"), "такт сверки не периода monitor"
    assert job.acts == "", "сверка блокировок пропускается под следованием и без кворума"
    assert job.wake == (), "такт сверки будится коммитом (решение — без wake)"


def test_merge_restores_what_the_profile_hands_out(w):
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "user", True)
    w.blocks.profile_put(p, "expiry", True)
    w.blocks.merge([d])
    assert w.reasons(d) == ["expiry", "user"], "после слияния копий устройство не получило причин профиля"
    assert w.addr(d) in w.closed()
    assert w.events("blocks").emitted == [], "слияние копий заговорило"
