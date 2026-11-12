"""_snapshot.py — снимок состояния шлюза: приём дельт, возраст, забыть слот.

Два времени, а не одно, — намеренно. Возраст снимка считается от времени
ПРИЁМА по часам сервера; `ts` шлюза хранится справочно. Шлюз без RTC, поднявшийся
раньше сети, нарисовал бы «состояние два часа назад» у совершенно свежего
снимка или, при ошибке в другую сторону, «минус три минуты».
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from awgbot.agent.slots.chan.live import SNAP, SNAP_AT, SNAP_REV, SNAP_TS, key, log
from awgbot.common.gwchan import gwsnapshot

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def snapshot_in(c: "Chan", slot_id: int, patch: Rec, rev: int, full: bool) -> bool:
    """Принять `snap` или `delta`. False — разрыв нумерации: вызывающий
    попросит полный снимок и начнёт счёт заново.

    Дельта накладывается на хранимый снимок, а не заменяет его: по каналу
    едет только разница, и хранить её отдельно значило бы держать два
    источника одной картинки.
    """
    rev_key = key(SNAP_REV, slot_id)
    have = int(c.store.get(rev_key) or 0)
    if full:
        snap = gwsnapshot.sanitize(patch)
    else:
        if rev != have + 1 or not have:
            log.info("канал линка: слот %s — разрыв нумерации (было %s, пришло %s)",
                     slot_id, have, rev)
            return False
        stored = c.p.hooks.snapshot(slot_id)
        if not stored:
            return False
        snap = gwsnapshot.apply_delta(stored, gwsnapshot.sanitize(patch))
    now = c.clock.now()
    if c.p.hooks.has("reserve_quorum_snapshot_in"):
        try:
            c.p.reserve.snapshot_in(int(slot_id), snap.get("quo"))   # кворум: взгляд шлюза из снимка
        except Exception as e:                            # noqa: BLE001
            log.info("кворум: поле quo снимка слота %s не разобрано: %s", slot_id, e)
    with c.store.tx():
        c.store.put(key(SNAP, slot_id), json.dumps(snap, ensure_ascii=False))
        c.store.put(rev_key, str(int(rev)))
        c.store.put(key(SNAP_AT, slot_id), c.clock.moment(now))
        c.store.put(key(SNAP_TS, slot_id), c.p.host.sent_at(patch.get("ts")))
    return True


def snapshot(c: "Chan", slot_id: int) -> Rec:
    return c.store.json(key(SNAP, slot_id), {})


def snapshot_age(c: "Chan", slot_id: int) -> int | None:
    """Секунд с приёма ПО ЧАСАМ СЕРВЕРА; None — снимка не было."""
    raw = c.store.get(key(SNAP_AT, slot_id)) or ""
    if not raw:
        return None
    try:
        return max(0, int(c.age(raw)))
    except ValueError:
        return None


def forget(c: "Chan", slot_id: int) -> None:
    """Замена устройства и снятие слота: ключи канала и документа уходят
    вместе с прежним устройством — по реестру слотовых ключей, пометка «устройство»;
    состояние шлюза в наборе обновлений — следом, у модуля обновлений."""
    c.cfg.forget(slot_id)
    for k in c.p.slots.slot_keys(slot_id, when="device", part="link"):
        c.store.put(k, "")
    # команда набора обновлений — тоже о прежнем устройстве: новое её не знает; ключ —
    # модуля обновлений, и снимает его он сам своим хранилищем
    c.p.updates.forget(slot_id)
    # канон своих списков не трогается: он общий, вернувшийся шлюз его получит
