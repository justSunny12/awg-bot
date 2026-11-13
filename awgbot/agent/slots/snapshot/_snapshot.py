"""_snapshot.py — снимок состояния шлюза: приём дельт, возраст, забыть слот.

Два времени, а не одно, — намеренно. Возраст снимка считается от времени
ПРИЁМА по часам сервера; `ts` шлюза хранится справочно. Шлюз без RTC, поднявшийся
раньше сети, нарисовал бы «состояние два часа назад» у совершенно свежего
снимка или, при ошибке в другую сторону, «минус три минуты».
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from awgbot.agent.slots import _awaited
from awgbot.agent.slots import _srvep
from awgbot.agent.slots.chan.live import SNAP, SNAP_AT, SNAP_REV, SNAP_TS, UNREAD_TOLD, key, log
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
    seen = _srvep.judge(c, snap)                           # где шлюз достучался до сервера (поле `srv_ep`)
    with c.store.tx():
        c.store.put(key(SNAP, slot_id), json.dumps(snap, ensure_ascii=False))
        c.store.put(rev_key, str(int(rev)))
        c.store.put(key(SNAP_AT, slot_id), c.clock.moment(now))
        c.store.put(key(SNAP_TS, slot_id), c.p.host.sent_at(patch.get("ts")))
        unread(c, slot_id, snap)
        if seen is not None:
            _srvep.put(c, slot_id, seen, c.clock.moment(now))
    if seen is not None:
        try:
            _srvep.tell(c, slot_id, seen)                 # слово администратору — у резерва, раз на адрес
        except Exception as e:                            # noqa: BLE001
            log.info("канал линка: слот %s — расхождение адреса сервера не сказано: %s", slot_id, e)
    return True


def unread(c: "Chan", slot_id: int, snap: Rec) -> None:
    """Непрочитанное на шлюзе без своего канала (поле `attn` принятого снимка): стало больше
    нуля — одно событие с числом, вернулось к нулю или поля нет — ждущее снимается. Сказано ли —
    своим ключом, одной записью с событием и снимком: новый полный снимок той же сессии того же
    числа второй раз не говорит. О шлюзе с ботом молчим: свои уведомления он показывает в чате."""
    n = _awaited.attn(snap)
    told_key = key(UNREAD_TOLD, slot_id)
    told = c.store.get(told_key) or ""
    if not n:
        if told:
            c.store.put(told_key, "")
            _awaited.withdraw(c.events, _awaited.unread_thread(slot_id))
        return
    if told:
        return
    gw = c.p.slots.gateway(slot_id)
    if gw is None or not _awaited.no_bot(c.p.slots.bot_off(slot_id), c.p.hooks.agent_caps(slot_id), snap):
        return
    c.store.put(told_key, str(n))
    _awaited.say_unread(c.events, {"id": int(gw.id), "name": str(c.p.slots.display(gw))}, n)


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
    # о прежнем устройстве: его ожидания разделов и непрочитанное больше не ждут человека
    _awaited.withdraw_answers(c.events, slot_id, _awaited.SECTIONS)
    _awaited.withdraw(c.events, _awaited.unread_thread(slot_id))
    # команда набора обновлений — тоже о прежнем устройстве: новое её не знает; ключ —
    # модуля обновлений, и снимает его он сам своим хранилищем
    c.p.updates.forget(slot_id)
    # канон своих списков не трогается: он общий, вернувшийся шлюз его получит
