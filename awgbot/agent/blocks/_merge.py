"""_merge.py — шаг слияния восстанавливаемой копии у причин блокировки.

Та же линия: основа — живая, причины — её (следствия жизни после копии), шага нет. Другая линия (живая
читается): причины перенесённых записей устройств — живые, заменой (их строки результата — записи копии
под теми же ключами или адресами, с чужой историей причин); причины заведённого слиянием профиля
(профиль администратора, которого в копии не было) — живые. Остальное — копии: что срок и учёт закрыли
к моменту восстановления, сверяют пересчёты подписок и учёта после шагов. Адреса в ядре — сверкой
после старта: в ядро вход не ходит.
"""
from __future__ import annotations

from awgbot.agent.blocks.store import Store
from awgbot.agent.kernel.merging import Merging


def step(store: Store, m: Merging) -> None:
    if m.same or m.other is None:
        return
    with store.tx():
        for old, new in m.ids.pairs("device", "live"):
            store.device_set(new, Store.other_device(m.other, old))
        for old, new in m.ids.pairs("profile", "live", born=True):
            store.profile_set(new, Store.other_profile(m.other, old))


__all__ = ["step"]
