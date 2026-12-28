"""_merge.py — шаг слияния восстанавливаемой копии у учёта трафика.

Та же линия: основа — живая, счётчики и квоты — её (расход после копии настоящий), шага нет. Другая
линия (живая читается): счётчики и предел перенесённых записей устройств — живые, заменой (шлюз считал
на этом хосте); квота и расход снятых устройств и шлюзов заведённого слиянием профиля администратора — живые. Базы дельт опроса не
переносятся, а у записи, которую занял перенос, базы копии снимаются: их заведёт первый опрос после
старта, иначе первая дельта посчиталась бы от чужого отсчёта (живые счётчики минус база копии —
задвоенный или потерянный расход). Строки записей копии на местах текущих слотов уходят до шагов всех модулей (фаза
`first`): их место занимает живая запись со своим счётом, и расход копии, уйди он при снятии записи в снятые шлюзы,
посчитался бы второй раз. Пороги и отметки исчерпания по всем профилям сверяет пересчёт после
шагов.
"""
from __future__ import annotations

from awgbot.agent.kernel.merging import Merging
from awgbot.agent.traffic.store import Store


def early(store: Store, m: Merging) -> None:
    if m.same or m.other is None:
        return
    with store.tx():
        for device in sorted(m.replaced):
            store.device_drop(device)


def step(store: Store, m: Merging) -> None:
    if m.same or m.other is None:
        return
    with store.tx():
        for old, new in m.ids.pairs("device", "live"):
            store.counters_set(new, Store.other_counters(m.other, old))
            store.samples_drop(new)
        for old, new in m.ids.pairs("profile", "live", born=True):
            store.quota_set(new, Store.other_quota(m.other, old))
            store.gone_set(new, Store.other_gone(m.other, old))


__all__ = ["early", "step"]
