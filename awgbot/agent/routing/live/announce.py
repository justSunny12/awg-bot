"""announce.py — слова такта живости администратору: в том же такте, что и действие, отметка «сказано»
(`routing_slot.announced`) и событие — одной записью.

Переложили на запасной путь — люди с российским адресом, это не авария; критичны только отказы, оставившие
людей без доступа (`unavailable`). Разные причины — разный ремонт: «шлюз молчит» чинят на линке, «за шлюзом
нет интернета» — на самом шлюзе. Слот «шлюзы второго сервера» объявляет сам резерв (переход на него и
возврат с него): обычных слов о нём нет. Слот, несущий трафик, стал чужой линии, а живого пригодного нет —
`unavailable · line` (слот — нёсший трафик, `also` — прочие слоты чужой линии), раз на эпизод.

Моменты (как в 4.2.0): `gateway_switched` — тем тактом, что переложил (причина — вердикт прежнего несущего:
зонд наружу не прошёл, а рукопожатие линка свежее — `path`, молчит и линк — `down`; уступил запасной —
`preferred`); `unavailable · gateway_down / no_path` — несущий недоступен по окну и переложить некуда (тот же
вердикт), `switch_refused` — некуда по интервалу автомата; `restored · gateway_up` — сказанный недоступным
несущий снова проходит; `standby_down` — запасной слот молчит всё окно замеров (окно заполнено, ни одного
хорошего), `standby_up` — сказанный молчащим набрал серию хороших (`UP_STREAK`). Каждое — раз на эпизод:
отметка `routing_slot.announced` снимается возвратом.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import window
from awgbot.agent.routing.live.decide import Round
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.model import UP_STREAK
from awgbot.agent.routing.store import SWITCHED
from awgbot.agent.slots.model import Slot
from awgbot.proto import events as ev


def refused_minutes(c: Core) -> int:
    """Сколько минут прошло с переключения на слот, который снова перестал отвечать (момент не разобрать —
    наименьший интервал автомата)."""
    try:
        return max(1, int(c.elapsed(c.store.get(SWITCHED)) // 60))
    except ValueError:
        return c.min_interval()


def _down(c: Core, act: Cand, why: str, dead: list[Cand]) -> dict[str, Any]:
    fields: dict[str, Any] = {"slot": act_mod.ref(act)}
    if why == "switch_refused":
        fields["minutes"] = refused_minutes(c)
        return fields
    if dead:
        fields["also"] = [act_mod.ref(g) for g in dead]
    if why == "gateway_down" and act.spare:
        fields["spare"] = True
    absent = c.spare.get().absent()
    if absent is not None:
        code, peer = absent
        fields["backup_why"] = code
        if peer:
            fields["peer"] = str(peer)
    return fields


def line(c: Core, rows: list[Slot], carried: int | None) -> None:
    """Пригодных слотов нет, маркировка погашена: «шлюзы требуют обновления» — раз на эпизод."""
    foreign = [s for s in rows if not s.usable]
    if not foreign:
        return
    head = next((s for s in foreign if int(s.id) == carried), foreign[0])
    if c.store.slot(int(head.id)).announced:
        return
    fields: dict[str, Any] = {"slot": act_mod.slot_ref(head)}
    also = [act_mod.slot_ref(s) for s in foreign if s.id != head.id]
    if also:
        fields["also"] = also
    with c.store.tx():
        c.store.slot_put(int(head.id), announced=True)
        c.events.emit(ev.evt_regionalRouting_unavailable, "line", fields)


def announce(c: Core, r: Round, raw_active: str, rows: list[Slot]) -> None:
    found, act = r.found, r.act
    if r.line is not None and r.switched_to is None:
        line(c, rows, r.line)
        return
    if act is None:
        return
    akey = act.slot
    announced = c.store.slot(akey).announced
    others = [g for g in found if g.slot != akey]
    if r.switched_to is not None:
        peer_slot = r.switched_to.slot == act_mod.PEER_SLOT or (r.prev is not None
                                                                and r.prev.slot == act_mod.PEER_SLOT)
        if not peer_slot or r.why == "line":
            fields: dict[str, Any] = {"to": act_mod.ref(r.switched_to), "reason": r.why or "down"}
            src = r.prev if r.why != "line" else next((act_mod.cand_of(s) for s in rows
                                                       if int(s.id) == r.line), None)
            if src is not None:
                fields["from"] = act_mod.ref(src)
            c.events.emit(ev.evt_regionalRouting_gateway_switched, "", fields)
    elif r.ok:
        if announced:
            # «шлюзы второго сервера» пропали этим тактом: возврат на свой объявляет резерв
            peer_gone = raw_active == str(act_mod.PEER_SLOT) and akey != act_mod.PEER_SLOT
            with c.store.tx():
                c.store.slot_put(akey, announced=False)
                if not peer_gone:
                    c.events.emit(ev.evt_regionalRouting_restored, "gateway_up", {"slot": act_mod.ref(act)})
    elif not announced and window.unavailable(c, act):
        dead: list[Cand] = []
        if r.refused:
            why = "switch_refused"
        else:
            dead = [g for g in others if window.unavailable(c, g)]
            why = "no_path" if r.verdict == "path" else "gateway_down"
        fields = _down(c, act, why, dead)
        with c.store.tx():
            c.store.slot_put(akey, announced=True)
            c.events.emit(ev.evt_regionalRouting_unavailable, why, fields)
    # запасные: молчит всё окно — без звука; ожил — «остаётся в резерве»
    for g in others:
        if g.slot == act_mod.PEER_SLOT:
            continue                                     # «шлюзы второго сервера» не отвечают — строка карточки
        row = c.store.slot(g.slot)
        if row.announced and r.ups.get(g.slot, 0) >= UP_STREAK:
            if akey == act_mod.PEER_SLOT:
                continue                                 # на шлюзах второго сервера: свой ожил — ждём интервал молча
            with c.store.tx():
                c.store.slot_put(g.slot, announced=False)
                c.events.emit(ev.evt_regionalRouting_standby_up, "", {"slot": act_mod.ref(g),
                                                                      "active": act_mod.ref(act)})
        elif not row.announced and window.dead(c, g.slot):
            span = c.window_size() * c.probe_seconds()
            with c.store.tx():
                c.store.slot_put(g.slot, announced=True)
                c.events.emit(ev.evt_regionalRouting_standby_down, "", {"slot": act_mod.ref(g),
                                                                        "active": act_mod.ref(act),
                                                                        "window": max(0, int(span))})


__all__ = ["announce", "line", "refused_minutes"]
