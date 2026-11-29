"""_merge.py — шаг слияния восстанавливаемой копии у подписок.

Та же линия: основа — живая, сроки — её, шага нет. Другая линия (живая читается): срок заведённого
слиянием профиля администратора — живой (в копии этого профиля не было). Прочие сроки — копии; что
истекло к моменту восстановления, закрывает пересчёт после шагов.
"""
from __future__ import annotations

from awgbot.agent.kernel.merging import Merging
from awgbot.agent.subscription.store import Store


def step(store: Store, m: Merging) -> None:
    if m.same or m.other is None:
        return
    with store.tx():
        for old, new in m.ids.pairs("profile", "live", born=True):
            store.sub_put_row(new, Store.other_sub(m.other, old))


__all__ = ["step"]
