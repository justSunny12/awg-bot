"""_tell.py — кто сообщает итог пробы: такт и отметка доставки.

Итог, который не получил никто (пробу закрыла постановка, срок, начало
следующей), отдаёт такт — на доставку, в аренду экземпляру модуля: сосед-процесс
(бот и команда терминала над одной базой) в это время тот же итог не отдаёт,
иначе в чате два сообщения; не доставленный — отдаёт после срока аренды, свой
экземпляр повторяет сразу. Доставлен — `told`. Такт же закрывает пробу,
кончившуюся без модуля, и убирает занятую, но брошенную запись старта. Пробу,
чей срок вышел, а принятая таблица в ядро ещё не вернулась, такт не закрывает:
её итог говорит «возвращено прежнее», и сказан он будет по факту возврата.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.firewall._ports import Refused
from awgbot.agent.firewall._trial import (TELL_LEASE_S, _abandoned, _close_untold, _drop_claim, _epoch, _starting,
                                          _untold_of, end_of, ended)
from awgbot.agent.firewall.model import TrialEnd
from awgbot.agent.firewall.store import Rec

if TYPE_CHECKING:
    from awgbot.agent.firewall.ops import Firewall


def tick(fw: "Firewall") -> list[TrialEnd]:
    with fw.store.snapshot():
        rec = fw.store.trial()
    if rec is not None and _starting(rec):
        if _abandoned(fw, rec):
            _drop_claim(fw, int(rec["id"]))              # старт не дошёл до пробы: записи нет, итога нет
    elif rec is not None:
        try:
            st = fw.p.core.host_state()
            # срок вышел, а принятая в ядро не вернулась (возврат повторяет такт службы хоста): итог
            # сказал бы «возвращено прежнее» раньше факта — запись живёт до возврата
            left = 1 if st.try_over else int(st.try_left)
        except Refused:
            left = 1                                     # не узнать — не «кончилась»: решит следующий такт
        if left <= 0:
            _close_untold(fw, int(rec["id"]), lambda r: ended(fw, r))
    with fw.store.snapshot():
        done = fw.store.last()
    if done is None or (done.get("told", True) and not _untold_of(done)):
        return []
    # итог отдаётся вызывающему в аренду на время доставки: сосед-процесс его в это время не отдаст
    now = _epoch(fw)
    out: list[TrialEnd] = []
    with fw.store.tx(immediate=True):
        done = fw.store.last()
        if done is None:
            return []

        def mine(e: Rec) -> bool:
            held = e.get("telling")
            lease: Rec = held if isinstance(held, dict) else {}
            return lease.get("by") == fw.token or float(lease.get("until") or 0) <= now

        lease = {"by": fw.token, "until": now + TELL_LEASE_S}
        untold = []
        for e in _untold_of(done):
            if mine(e):
                out.append(end_of({**e, "told": False}))
                e = {**e, "telling": lease}
            untold.append(e)
        new = {**done, "untold": untold} if untold else {k: v for k, v in done.items() if k != "untold"}
        if not done.get("told", True) and mine(done):
            out.append(end_of(done))
            new["telling"] = lease
        if out:
            fw.store.last_put(new)
    return out


def told(fw: "Firewall", trial: int) -> bool:
    with fw.store.tx(immediate=True):
        done = fw.store.last()
        if done is None:
            return False
        if int(done["id"]) == int(trial):
            if done.get("told", True):
                return False
            fw.store.last_put({**done, "told": True})
            return True
        rest = [e for e in _untold_of(done) if int(e["id"]) != int(trial)]
        if len(rest) == len(_untold_of(done)):
            return False
        fw.store.last_put({**done, "untold": rest})
    return True
