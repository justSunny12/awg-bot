"""_chport.py — порт канала: смена без обрыва; забыть документ слота."""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.slots.chan.live import CHPORT_CUR, CHPORT_PREV, CHPORT_PREV_DAYS, log

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan


def tick(c: "Chan", cur: int | None = None) -> None:
    """Заметить смену routing.link_channel_port: прежний порт остаётся в
    слушателях и файерволе, пока шлюзы не переедут на новый (документ
    везёт порт в env), но не дольше недели."""
    cur = int(c.p.host.channel_port() if cur is None else cur)
    known = c.store.get(CHPORT_CUR) or ""
    if known == str(cur):
        return
    with c.store.tx():
        changed = known.isdigit() and int(known) != cur
        if changed:
            c.store.put(CHPORT_PREV, f"{known}|{c.now_iso()}")
            log.info("канал линка: порт сменился %s → %s, прежний слушаем ещё %s дн", known, cur, CHPORT_PREV_DAYS)
        c.store.put(CHPORT_CUR, str(cur))
    if changed and c.p.hooks.has("backup_event_mark"):
        c.p.backups.event("chport")              # порт уже едет в юниты шлюзов


def ports(c: "Chan", cur: int | None = None) -> list[int]:
    """Порты канала для слушателя и файервола: текущий и прежний, пока тот
    не отслужил неделю."""
    cur = int(c.p.host.channel_port() if cur is None else cur)
    raw = c.store.get(CHPORT_PREV) or ""
    port, _, since = raw.partition("|")
    if port.isdigit() and int(port) != cur and since:
        try:
            age: float | None = c.age(since)
        except ValueError:
            age = None
        if age is not None and age < CHPORT_PREV_DAYS * 86400:
            return [cur, int(port)]
        c.store.put(CHPORT_PREV, "")
    return [cur]


def forget(c: "Chan", slot_id: int) -> None:
    """Состояние документа слота — по реестру слотовых ключей."""
    for k in c.p.slots.slot_keys(slot_id, part="cfg"):
        c.store.put(k, "")
