"""_merge.py — шаг слияния восстанавливаемой копии у доступа через шлюзы.

Та же линия (основа — живая, вторая — копия): у совпавших профилей (журнал перенумерации, сторона копии —
его кладёт модуль профилей) разрешение и личный список — из копии, у совпавших записей устройств вне слотов
— переключатель из копии: это решения человека. Живость слотов — живая (основа).

Другая линия (основа — копия, вторая — живая): живость слотов, снятых после копии, уходит при любой
второй базе, в том числе нечитаемой (4.2.0 забывал снятый слот до переноса текущих): иначе слот с тем
же номером, заведённый потом, начнёт с чужого простоя. Живая читается — ещё у перенесённых записей
устройств слотов переключатель живой; у профиля, заведённого слиянием копией живого, — живое
разрешение (личного списка 4.2.0 ему не переносил); живость текущих слотов (`live`, `added`) — живая по
номеру слота: иначе после старта повторное «шлюз недоступен» о лежащем и ни слова, когда он вернётся.
"""
from __future__ import annotations

from awgbot.agent.kernel.merging import Merging
from awgbot.agent.routing.store import Store

MOVED = ("live", "added")


def _grant(store: Store, profile: int, at: str | None) -> None:
    if at is None:
        store.grant_drop(profile)
    else:
        store.grant_drop(profile)
        store.grant_put(profile, at)


def _switch(store: Store, device: int, on: bool | None) -> None:
    if on is None:
        store.switch_drop(device)
    else:
        store.switch_put(device, on)


def _same(store: Store, m: Merging) -> None:
    assert m.other is not None
    grants, switches = Store.other_grants(m.other), Store.other_switches(m.other)
    domains = Store.other_domains(m.other)
    for old, new in m.ids.pairs("profile", "copy"):
        _grant(store, new, grants.get(old))
        store.domains_clear(new)
        for domain, at in domains.get(old, []):
            store.domain_add(new, domain, at)
    for old, new in m.ids.pairs("device", "copy"):
        _switch(store, new, switches.get(old))


def _other(store: Store, m: Merging) -> None:
    assert m.other is not None
    grants, switches = Store.other_grants(m.other), Store.other_switches(m.other)
    for old, new in m.ids.pairs("device", "live"):
        _switch(store, new, switches.get(old))
    for old, new in m.ids.pairs("profile", "live", born=True):
        _grant(store, new, grants.get(old))
    slots = Store.other_slots(m.other)
    for n, fate in sorted(m.fates.items()):
        if fate not in MOVED:
            continue
        got = slots.get(n)
        if got is None:
            store.slot_drop(n)
        else:
            store.slot_put(n, up=got.up, announced=got.announced, down_since=got.down_since)


def step(store: Store, m: Merging) -> None:
    if m.same:
        if m.other is not None:
            with store.tx():
                _same(store, m)
        return
    with store.tx():
        for n, fate in sorted(m.fates.items()):
            if fate == "gone":
                store.slot_drop(n)
        if m.other is not None:
            _other(store, m)


__all__ = ["step"]
