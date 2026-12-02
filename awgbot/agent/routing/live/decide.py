"""decide.py — решение такта живости по замерам: серии, окно, удержание, переключение, рубильник — одной
транзакцией под замком переключения.

Переключение: несущий трафик слот недоступен, первый в порядке `ranked` (несущий — сразу за предпочтительным,
слоты в замене устройства — в конце) среди слотов с серией хороших — не он сам, интервал с прошлого автоматического прошёл, автопереключение
включено, удержания нет. Несущий и резервный ожили одним тактом — трафик остаётся на несущем, если резервный не
предпочтительный: без причины адрес людям не меняем. Несущий трафик слот стал чужой линии — трафик уходит с
него этим же тактом на живой пригодный, без интервала и без выключателя автомата (`reason: line`); живого нет —
рубильник гаснет.

Несущего нет (ключ не записан: первый слот, ключ опустел после слияния копии) — такт выбирает его сам: первый
отвечающий в порядке `ranked`, никто — первый в порядке; функция выключена — первый в порядке без зондов. Это
выбор, а не переключение: без события и без отметки времени (интервал автомата не тратится), как холодный старт.
Выбранного автомат тем же тактом не трогает, а окно выбранного начинается заново: провалы, которые оно помнит со
времён резервного, — не про несущего. Ключ сдвинула рука, пока шли зонды (и опустошила: слот снят), — выбора
нет: состав, по которому выбирал бы такт, мог уже уйти.

Слот в замене устройства истории не ведёт: такт его не меряет, запись памяти чистая, серия 0, в окно ничего не
ложится; недоступен он по признаку (`window.unavailable`), отметка падения — как у недоступного. После `hello`
новым ключом слот начинает с чистого листа: резервный зондируется сам, серия и цель автомата — по его тактам.
Замена кончилась, пока шли зонды, — замера нет: не узнали, окно и серия как были, слот из выбора не выпадает
(иначе несущий на такт перестал бы быть несущим и выбор такта молча взял бы другого).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import window
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.model import UP_STREAK, SwitchWhy, Verdict
from awgbot.agent.routing.store import ACTIVE, HOLD, SWITCHED


@dataclass
class Round:
    """Такт: что замерено и что решено."""
    found: list[Cand]
    results: dict[int, Verdict]
    act: Cand | None
    prev: Cand | None                                     # несущий на входе решения
    verdict: Verdict
    line: int | None = None                               # несущий трафик слот чужой линии (номер)
    ups: dict[int, int] = field(default_factory=dict)
    switched_to: Cand | None = None
    chosen: Cand | None = None                            # несущего не было — выбран этим тактом
    why: SwitchWhy | None = None
    refused: bool = False
    ok: bool = False


def _target(c: Core, r: Round, exclude: int | None) -> Cand | None:
    return next((g for g in act_mod.ranked(r.found) if g.slot != exclude and r.ups.get(g.slot, 0) >= UP_STREAK
                 and not window.unavailable(c, g)), None)


def _switch(c: Core, r: Round, cand: Cand, why: SwitchWhy, old: int | None) -> None:
    r.switched_to, r.why = cand, why
    c.store.put(ACTIVE, str(cand.slot))
    c.store.put(SWITCHED, c.clock.moment())
    if old is not None:
        # об отвале прежнего несущего говорит само переключение: его «снова в строю» придёт хвостом «в резерве»
        c.store.slot_put(old, announced=True)
        window.reset(c, old)
        act_mod.forget(c, old)
    # с чистого листа: у нового несущего в окне могли остаться неудачи со времён, когда он был резервным
    window.reset(c, cand.slot)
    act_mod.forget(c, cand.slot)
    r.act = cand
    r.verdict = r.results.get(cand.slot, "down")


def _choose(c: Core, r: Round) -> None:
    order = act_mod.ranked(r.found)
    g = next((g for g in order if r.results.get(g.slot) == "ok"), order[0])
    c.store.put(ACTIVE, str(g.slot))
    window.reset(c, g.slot)                               # с чистого листа, как у переключения
    act_mod.forget(c, g.slot)                             # кэш зонда резервного — не про несущего
    r.chosen = r.act = r.prev = g
    r.verdict = r.results.get(g.slot, "down")


def decide(c: Core, r: Round, *, engaged: bool, was_on: bool, hand_moved: bool) -> None:
    with c.store.tx():
        if r.act is None and r.line is None and r.found and not hand_moved:
            _choose(c, r)
        if not engaged:
            # решение, а не измерение: выключение доступа администратором — не дребезг
            for g in r.found:
                c.store.slot_put(g.slot, up=0)
                r.ups[g.slot] = 0
            window.reset(c)
            r.ok = False
            return
        for g in r.found:
            row = c.store.slot(g.slot)
            if g.replacing:
                window.reset(c, g.slot)
                act_mod.forget(c, g.slot)
                up = 0
                if row.up:
                    c.store.slot_put(g.slot, up=0)
            elif g.slot not in r.results:
                r.ups[g.slot] = row.up
                continue
            else:
                good = r.results.get(g.slot) == "ok"
                window.push(c, g, good)
                up = min(row.up + 1, UP_STREAK) if good else 0
                c.store.slot_put(g.slot, up=up)
            r.ups[g.slot] = up
            if window.unavailable(c, g):
                if not row.down_since:
                    c.store.slot_put(g.slot, down_since=str(c.epoch()))   # окно помнит минуты, а лежит он с этого
            elif up >= UP_STREAK:
                c.store.slot_put(g.slot, down_since="")
        if r.line is not None:
            target = _target(c, r, None)
            if target is not None:
                _switch(c, r, target, "line", r.line)
                r.ok = r.verdict == "ok"
            else:
                r.ok = False
            return
        if r.act is None:
            r.ok = False
            return
        akey = r.act.slot
        a_up = r.ups.get(akey, 0)
        hold = c.store.get(HOLD)
        if hold and hold == str(akey) and a_up >= UP_STREAK:
            c.store.put(HOLD, "")                        # ожил — удержание снято
            hold = ""
        unavailable = window.unavailable(c, r.act)
        if (len(r.found) > 1 and unavailable and not hand_moved and r.chosen is None and c.failover()
                and hold != str(akey)):
            cand = next((g for g in act_mod.ranked(r.found, keep=r.act) if r.ups.get(g.slot, 0) >= UP_STREAK), None)
            if cand is not None and cand.slot != akey:
                if window.interval_ok(c):
                    old_verdict = r.verdict
                    _switch(c, r, cand, "path" if old_verdict == "path" else "down", akey)
                    unavailable = False
                    a_up = r.ups.get(cand.slot, 0)
                else:
                    r.refused = True
        if r.verdict == "ok":
            r.ok = True if (was_on or r.switched_to is not None) else a_up >= UP_STREAK
        else:
            # окно после переключения свежее: отметка падения (снимается только серией хороших) держит
            # рубильник выключенным, пока слот не ожил по-настоящему
            fell = bool(c.store.slot(r.act.slot).down_since)
            r.ok = was_on and not unavailable and not fell


__all__ = ["Round", "decide"]
