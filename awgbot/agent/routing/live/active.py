"""active.py — слоты выбора и слот, несущий трафик: состав, переключение рукой и автоматом, уход слота.

Слоты выбора — пригодные слоты по номеру; порядок выбора несущего — `ranked`. Пригодный — шлюз своей линии
выпуска (`Slot.usable`); слот чужой линии в выбор не входит.

Несущий — записанный выбор (`routing_active_gateway`), а не догадка по порядку: ключа нет — несущего нет, пока
его не выберет шаг холодного старта или такт. Признак «предпочтительный» решает только порядок выбора, когда
несущего нет, он недоступен или уходит; сам по себе трафик не двигает.

Переключение — одна правка образа политики (маршрут таблицы доступа — в линк слота), маркировка не
снимается ни на такт; под замком переключения, общим с тактом: кто активный, маршрут и запись активного —
одной парой. Рукой — интервал автомата не трогается (он защищает от автомата, не от человека);
переключили рукой на лежащий — удержание: автомат его не перекладывает обратно, пока он не оживёт.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import window
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.model import SWITCHING, ENABLED, UP_STREAK
from awgbot.agent.routing.store import ACTIVE, HOLD, SWITCHED
from awgbot.agent.slots.model import Slot
from awgbot.core.route.model import PolicyResult
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.routing")

SWITCH_WAIT_S: Final = 2.0                # сколько рука ждёт замок переключения, занятый автоматом


def label(slot: Slot) -> str:
    """Имя слота полю события: «имя (подпись)», как его показывают экраны."""
    return f"{slot.name} ({slot.label})" if slot.label else str(slot.name)


def ref(cand: Cand) -> dict[str, object]:
    return {"id": int(cand.slot), "name": cand.name}


def slot_ref(slot: Slot) -> dict[str, object]:
    return {"id": int(slot.id), "name": label(slot)}


def cand_of(slot: Slot) -> Cand:
    return Cand(slot=int(slot.id), link=str(slot.link), preferred=bool(slot.preferred),
                replacing=bool(slot.replacing), name=label(slot), born=str(slot.created_at))


def cands_of(rows: list[Slot]) -> list[Cand]:
    return [cand_of(s) for s in rows if s.usable]


def cands(c: Core, rows: list[Slot] | None = None) -> list[Cand]:
    return cands_of(c.slots.list() if rows is None else rows)


def same(found: list[Cand], rows: list[Slot]) -> list[Cand]:
    """Слоты выбора свежего состава, замеренные тактом: признаки — из `rows`, номер и поколение — из `found`.
    Слот, снятый за время зондов, выпадает; появившийся — ждёт своих замеров следующим тактом."""
    probed = {(g.slot, g.born) for g in found}
    return [g for g in cands_of(rows) if (g.slot, g.born) in probed]


def preferred(found: list[Cand]) -> Cand | None:
    """Предпочтительный среди слотов выбора; единственное место, где маршрутизация читает признак."""
    return next((g for g in found if g.preferred), None)


def ranked(found: list[Cand], keep: Cand | None = None) -> list[Cand]:
    """Порядок выбора несущего: предпочтительный, затем `keep` (прежний несущий), затем остальные по номеру; слоты в
    замене устройства — в конце, в том же порядке между собой: линк такого слота в карантине, и «первый в порядке»
    без ответов не должен ложиться на него, пока есть другой."""
    first = preferred(found)
    head = [g for g in (first, keep) if g is not None]
    head = [g for i, g in enumerate(head) if all(h.slot != g.slot for h in head[:i])]
    taken = {g.slot for g in head}
    order = head + sorted((g for g in found if g.slot not in taken), key=lambda g: g.slot)
    return [g for g in order if not g.replacing] + [g for g in order if g.replacing]


def active(c: Core, found: list[Cand]) -> Cand | None:
    """Слот, несущий трафик, — по записанному ключу; ключа нет или слот не из выбора — `None`."""
    raw = c.store.get(ACTIVE)
    return next((g for g in found if str(g.slot) == raw), None) if raw else None


def foreign(raw: str, rows: list[Slot]) -> int | None:
    """Записанный несущий — слот чужой линии: его номер. Ключ пуст, называет слот выбора или слот, строки
    которого нет, — `None`: последний — то же, что пустой ключ."""
    return next((int(s.id) for s in rows if str(s.id) == raw and not s.usable), None) if raw else None


def missed(what: str, got: PolicyResult) -> None:
    """Часть образа политики не встала (образ принят; служба хоста доставит своим тактом) — строка журнала."""
    for m in got.missed:
        log.warning("routing: %s: часть %s%s не встала (%s) %s", what, m.part, "" if m.slot is None else f" {m.slot}",
                    m.why, m.text)


def forget(c: Core, slot: int) -> None:
    """Память зондов слота — и резервного, и несущего: после смены роли кэш вердикта и база счётчиков сняты
    для прежней. Поля записи обнуляются, сама запись остаётся: заводит и убирает её только такт."""
    m = c.mem.slots.get(slot)
    if m is not None:
        m.standby_next, m.standby_last, m.evidence = 0.0, None, None


def switch_now(c: Core, cand: Cand, found: list[Cand], *, manual: bool) -> None:
    cur = active(c, found)
    if cur is not None and cur.slot == cand.slot:
        return
    c.mem.routed()                                        # маршрут снова ведётся — снимать его есть что
    got = c.host.active_put(c.table(), cand.link)
    missed("переключение", got)
    if not got.missed:
        c.mem.unrouted = False                            # маршрут несущего на месте — долга такта больше нет
    # «лежащий» — недоступен по окну и не набрал серии хороших (ожил — уже живой, хоть окно и помнит провал)
    dead = window.unavailable(c, cand) and c.store.slot(cand.slot).up < UP_STREAK
    window.reset(c, cand.slot)
    forget(c, cand.slot)
    if cur is not None:
        forget(c, cur.slot)
    with c.store.tx():
        c.store.put(ACTIVE, str(cand.slot))
        if manual:
            c.store.put(HOLD, str(cand.slot) if dead else "")
        else:
            c.store.put(SWITCHED, c.clock.moment())
    log.info("routing: %s переключение на слот %s (%s)", "ручное" if manual else "автоматическое", cand.slot,
             cand.link)


def switch(c: Core, cand: Cand, found: list[Cand], *, manual: bool) -> None:
    """Под замком переключения: ждёт его `SWITCH_WAIT_S`, дальше `busy{why: switching}` — ничего не тронуто,
    пройдёт само."""
    if not c.switch.acquire(timeout=SWITCH_WAIT_S):
        raise ApiError("busy", {"why": SWITCHING})
    try:
        switch_now(c, cand, found, manual=manual)
    finally:
        c.switch.release()


def release(c: Core, slot: int) -> None:
    """Слот уходит — увести с него трафик. Записанный ключ несущего называет его (слот выбора или чужой линии) —
    трафик на первого в порядке `ranked` среди оставшихся слотов выбора, кто не недоступен по окну (таких нет —
    на первого в этом порядке; оставшихся нет — маркировка гаснет, ключ пуст). Перекладка не удалась — отказ,
    слот как был. Ушёл последний слот — функция выключается: новый шлюз не понесёт трафик, пока администратор не
    включит её сам.

    Таблицу слота в образе `release` не снимает: снимает такт, когда номера нет в составе (по коммиту снятия). Снятие
    здесь было бы по намерению — отказ шага после `release` оставил бы живой слот без таблицы, и зонд резервного с
    его меткой ушёл бы основной таблицей.

    Историю слота (строку, окно, серии, удержание) `release` не стирает: слот ещё на месте, и отказ следующего
    шага снятия оставил бы живой слот без истории. Строку и ключи стирает порт `slots.Traffic.forget` в
    транзакции, где строка слота уходит; память — такт по своему чтению состава.

    Чтение ключа и перекладка — под замком переключения, ждать его сколько надо (уход слота из-за такта не
    отменяется): иначе такт между ними переписал бы ключ, и трафик ушёл бы на снимаемый слот."""
    last = not [s for s in c.slots.list() if int(s.id) != int(slot)]
    with c.switch:
        found = cands(c)
        if c.store.get(ACTIVE) == str(slot):
            others = [g for g in found if g.slot != slot]
            if others:
                order = ranked(others)
                target = next((g for g in order if not window.unavailable(c, g)), order[0])
                switch_now(c, target, found, manual=True)
            else:
                with c.mutation:
                    c.host.hooks_put(())
                c.store.put(ACTIVE, "")
    if last and c.on():
        try:
            c.conf.put(ENABLED, False)
        except (ApiError, OSError) as e:
            log.warning("routing: ушёл последний слот, а функция не выключена: %s", e)


__all__ = ["SWITCH_WAIT_S", "active", "cand_of", "cands", "cands_of", "foreign", "forget", "label", "missed",
           "preferred", "ranked", "ref", "release", "same", "slot_ref", "switch", "switch_now"]
