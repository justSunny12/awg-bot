"""start.py — начало пробы: запись занимается до пробной таблицы, событие начала — когда запись стала пробой.

Прошлая проба, чья запись осталась (срок вышел, а такт ещё не закрыл), закрывается первой — её итог
выпускается раньше начала новой. Второй старт (сосед-процесс) видит занятую запись и до службы хоста не
доходит: постановка поверх идущей пробы молча подменила бы её таблицу. Проба в ядре без записи (её начал
другой процесс, запись которого пропала) — тоже «проба идёт».
"""
from __future__ import annotations

from awgbot.agent.firewall import put as fw_put
from awgbot.agent.firewall._core import Core, failed
from awgbot.agent.firewall.model import TRIAL_GONE, TRIAL_RUNNING, By, Trial
from awgbot.agent.firewall.store import Rec
from awgbot.agent.firewall.trial import record
from awgbot.agent.firewall.trial.end import left
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto import events as ev


def start(c: Core, allow: list[str], seconds: int, by: By) -> Trial:
    with c.store.snapshot():
        rec = c.store.trial()
    if rec is not None and record.starting(rec):
        if not record.abandoned(c, rec):
            raise failed(TRIAL_RUNNING)                  # сосед начинает пробу прямо сейчас
        record.drop_claim(c, int(rec["id"]))
    elif rec is not None:
        if left(c) > 0:
            raise failed(TRIAL_RUNNING)
        tid = int(rec["id"])
        with c.store.tx(immediate=True):                 # прежняя кончилась, а запись осталась: её итог — первым
            cur = c.store.trial()
            if cur is not None and int(cur["id"]) == tid:
                record.close(c, cur, record.ended(c, cur))
    base = c.allow()
    was = list(base) if c.enabled() else None
    with c.store.tx(immediate=True):
        if c.store.trial() is not None:
            raise failed(TRIAL_RUNNING)
        prev = c.store.last()
        tid = int((prev or {}).get("id") or 0) + 1
        now = c.epoch()
        claim: Rec = {"id": tid, "until": now + int(seconds), "at": now, "seconds": int(seconds),
                      "allow": list(allow), "was": was, "base": list(base), "kind": "on" if was is None else "list",
                      "by": record.by_rec(by), "phase": record.STARTING}
        c.store.trial_put(claim)
    try:
        st = c.host.state()
        if int(st.try_left) > 0:
            raise failed(TRIAL_RUNNING)
        if not st.accepted:
            fw_put.put(c, c.spec().host)                 # пробе есть куда возвращаться
        c.host.try_(c.spec(allow=allow, filter=True).host, int(seconds))
    except BaseException:
        record.drop_claim(c, tid)
        raise
    mine = False
    with c.store.tx(immediate=True):
        cur = c.store.trial()
        if cur is not None and int(cur["id"]) == tid and record.starting(cur):
            mine = True
            new: Rec = {k: v for k, v in cur.items() if k not in ("phase", "at")}
            new["until"] = c.epoch() + int(seconds)       # срок — от постановки, а не от занятия записи
            c.store.trial_put(new)
            trial = record.trial_of(new)
            fields: dict[str, object] = {"trial": tid, "by_channel": by.channel, "until": trial.until,
                                         "seconds": int(seconds), "allow": list(allow)}
            if by.user:
                fields["by_user"] = by.user
            if was is not None:
                fields["was"] = list(was)
            c.events.emit(ev.evt_firewall_applied_unconfirmed, "", fields)
    if not mine:
        # занятую запись закрыл или убрал сосед (выключение фильтра, брошенной сочли): проба без записи
        # не нужна — снять её, пробовать заново
        try:
            c.host.try_end()
        except HostRefused:
            pass                                         # снимет срок
        raise failed(TRIAL_GONE)
    return trial


__all__ = ["start"]
