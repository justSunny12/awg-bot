"""_merge.py — шаг слияния восстанавливаемой копии у профилей.

Та же линия (основа — живая, вторая — копия): у совпавшего профиля — тот же номер и то же время создания
(другое время при том же номере — другая сущность, номер достался новой: остаются значения живой) —
имя, предел мест и вид берутся из копии: копию возвращают ради того, что человек в ней задавал. Прочее
у профиля (срок, учёт, причины) — живое: это следствия жизни после копии. Совпавшие — в журнал
перенумерации стороной копии: по ним сливают свои строки верхние модули.

Другая линия (основа — копия, вторая — живая): переносятся только устройства текущих слотов, и их
владелец — администратор. Его профиль в результате — профиль участника, который шаг идентичности
сделал администратором; у того профиля нет — заводится копией живого профиля администратора
(отметка «заведён»: срок, квоту и причины такого профиля верхние модули берут из живой). Слотов к
переносу нет — шага нет: профиль администратора заведёт шаг старта. Не читается живая — шага нет.
"""
from __future__ import annotations

from awgbot.agent.kernel.merging import Merging
from awgbot.agent.users.store import Store

MOVED = ("live", "added")                     # судьбы слотов, чьи устройства переносятся из живой


def _same(store: Store, m: Merging) -> None:
    assert m.other is not None
    with store.tx():
        for row in Store.other_profiles(m.other):
            got = store.get(int(row["id"]))
            if got is None or got["is_service"] or str(got["created_at"]) != str(row["created_at"]):
                continue
            store.terms_put(int(row["id"]), str(row["name"]), int(row["device_limit"]), str(row["kind"]))
            m.ids.put("profile", "copy", int(row["id"]), int(row["id"]))


def _other(store: Store, m: Merging) -> None:
    assert m.other is not None
    if not any(f in MOVED for f in m.fates.values()):
        return
    with store.tx():
        for old, new in m.ids.pairs("participant", "live"):
            live = Store.other_of_participant(m.other, old)
            if live is None:
                continue
            got = store.of_participant(new)
            if got is not None:
                m.ids.put("profile", "live", int(live["id"]), int(got["id"]))
                continue
            made = store.insert(str(live["name"]), int(live["device_limit"]), str(live["created_at"]),
                                kind=str(live["kind"]), state=str(live["activation_status"]), participant=new)
            m.ids.put("profile", "live", int(live["id"]), made, born=True)


def step(store: Store, m: Merging) -> None:
    if m.other is None:
        return
    if m.same:
        _same(store, m)
    else:
        _other(store, m)


__all__ = ["MOVED", "step"]
