"""tick.py — такт `firewall.trial`: проба кончилась без этого модуля.

Записи пробы нет — службу хоста не спрашивать. Проба числится, а в ядре её нет (срок вышел, её сняла
другая постановка или перезапуск службы хоста) — запись закрывается итогом по факту, событие — тем же
шагом. Срок вышел, а принятая таблица в ядро ещё не вернулась (возврат повторяет такт службы хоста), —
запись живёт до возврата: итог сказал бы «возвращено прежнее» раньше факта. Служба хоста не ответила —
не «кончилась»: решит следующий такт. Занятая и брошенная запись старта убирается молча. Ответ — когда
разбудить такт снова: к сроку идущей пробы и ещё немного.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.firewall._core import Core
from awgbot.agent.firewall.trial import record
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.types import Moment

DUE_SLACK_S: Final = 2                                   # такт — через столько после срока пробы


def due(c: Core) -> Moment | None:
    with c.store.snapshot():
        rec = c.store.trial()
    if rec is None:
        return None
    at = float(rec.get("at") or 0) + record.START_GRACE_S + 1 if record.starting(rec) \
        else float(rec.get("until") or 0) + DUE_SLACK_S
    return record.moment(at) if at > c.epoch() else None


def tick(c: Core) -> Moment | None:
    with c.store.snapshot():
        rec = c.store.trial()
    if rec is None:
        return None
    if record.starting(rec):
        if record.abandoned(c, rec):
            record.drop_claim(c, int(rec["id"]))         # старт не дошёл до пробы: записи нет, итога нет
        return due(c)
    try:
        st = c.host.state()
        left = 1 if st.try_over else int(st.try_left)
    except HostRefused:
        left = 1
    if left <= 0:
        tid = int(rec["id"])
        with c.store.tx(immediate=True):
            cur = c.store.trial()
            if cur is not None and int(cur["id"]) == tid and not record.starting(cur):
                record.close(c, cur, record.ended(c, cur))
    return due(c)


__all__ = ["DUE_SLACK_S", "due", "tick"]
