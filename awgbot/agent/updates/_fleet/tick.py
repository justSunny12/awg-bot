"""tick.py — такт `updates.fleet` и действия кнопок набора: ход, его слова шлюзам, события, шаг сервера.

Порядок исполнения итога такта: события (слово хода дополняется — ключ `live` события `fleet_progress`),
слова шлюзам (`slots.say`; фиксация и откат удержания снимают пометку только сданными в сессию), затем действие
сервера над собой — оно может перезапустить процесс, поэтому последним. Отказ ступени сервера — откат набора тем
же тактом. Слова шлюза (`upd_ack`) и приветствие приходят портом `slots.Rider` в потоке слушателя канала: решение
записывается и говорится сразу; слова шлюзам и шаг сервера по записи ведёт такт, разбуженный тут же — перезапуск
между решением и тактом ничего не теряет. В памяти процесса остаётся одна пометка: слово хода изменилось решением
вне такта (его дополнит такт).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import outside, plan, rollback, server
from awgbot.agent.updates._fleet.common import (GW_STEP_MAX_S, IN_FLIGHT, LOST_AFTER_S, STEP_MAX_S, Emit, Out, Rec,
                                                rec_reason)
from awgbot.agent.updates._fleet.state import gw, installing, occupied, read, run
from awgbot.agent.updates.model import BUSY_WAIT_S
from awgbot.agent.updates.github.release import plain
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.updates")

JOB: Final = "updates.fleet"
_VARIANT: Final = {"running": "step", "rolling_back": "rolling_back", "done": "done", "rolled_back": "rolled_back",
                   "rollback_failed": "rollback_failed"}
_FINAL: Final = ("done", "rolled_back", "rollback_failed")
_LOOPS: Final = 8                                       # отказ ступени — откат тем же тактом, не бесконечно


def progress(c: Ctx, r: Rec, variant: str) -> Emit:
    fields: dict[str, object] = {"run": str(r.get("id") or ""), "tag": plain(str(r.get("tag") or ""))}
    if variant in ("started", "step", "rolling_back"):
        n, total = plan.progress(c, r)
        fields["n"], fields["total"] = n, total
    cur = next((s for s in c.store.gw_slots() if gw(c, s).get("run") == r.get("id")
                and gw(c, s).get("state") in IN_FLIGHT + ("reverting",)), None)
    if cur is not None and variant in ("step", "rolling_back"):
        row = plan.any_of(plan.gateways(c), cur)
        fields["slot"] = {"id": int(cur), "name": str(row["name"]) if row is not None else ""}
    why = rec_reason(r.get("reason")) if variant in ("rolling_back", "rolled_back", "rollback_failed") else None
    if variant == "rollback_failed" and why is None:
        why = rec_reason(r.get("reason_main"))
    if why is not None:
        fields["reason"] = why.why
        if why.code:
            fields["code"] = why.code
        if why.detail:
            fields["os"] = why.detail
    return Emit(ev.evt_softwareUpdate_fleet_progress, variant, fields)


def _progress_of(c: Ctx, out: Out) -> list[Emit]:
    if not (out.live or out.final):
        return []                                       # слово хода не менялось — запись хода не читаем
    r = run(c)
    variant = _VARIANT.get(str(r.get("state") or ""))
    if not r.get("id") or variant is None:
        return []
    if variant in _FINAL:
        return [progress(c, r, variant)] if out.final else []
    return [progress(c, r, variant)] if out.live else []


def _say(c: Ctx, slot: int, kind: str, body: Rec) -> bool:
    assert c.slots is not None
    try:
        # виды набора — литералами: в канал уходят только они
        if kind == "upd":
            return bool(c.slots.say(slot, "upd", body))
        if kind == "upd_commit":
            return bool(c.slots.say(slot, "upd_commit", body))
        if kind == "upd_revert":
            return bool(c.slots.say(slot, "upd_revert", body))
    except ApiError as e:
        log.warning("набор: слоту %s «%s» не ушло: %s", slot, kind, e)
        return False
    log.warning("набор: неизвестный вид «%s» слоту %s — не отправлен", kind, slot)
    return False


def process(c: Ctx, out: Out) -> None:
    for _ in range(_LOOPS):
        for e in out.emits + _progress_of(c, out):
            c.events.emit(e.kind, e.variant, e.fields)
        for slot, kind, body in out.send:
            if not _say(c, slot, kind, body):
                log.info("набор: слоту %s «%s» не ушло — повторю на связи", slot, kind)
                continue
            if kind in ("upd_commit", "upd_revert"):
                outside.delivered(c, slot, kind, body)
        if not out.server:
            return
        out = server.act(c, out)


def kick(c: Ctx) -> None:
    """Разбудить такт набора делом: приветствие шлюза, его ответ, кнопка. Такой такт (и первый после старта
    процесса) ведёт набор целиком, а не только при делах, видимых по записям: шлюз без записей в наборе, вышедший на
    связь не той версией, получает догон или следование (так приветствие и старт вели такт в выпуске 4.2.0); такт
    по расписанию без дел у шлюзов выходит сразу."""
    with c.mem.lock:
        c.mem.kick = True
    c.timer.wake(JOB)


def decided(c: Ctx, out: Out) -> None:
    """Итог решения вне такта (слово шлюза, приветствие): события — сразу (запись уже изменена, перезапуск до такта
    потерял бы их); «слово хода изменилось» — пометкой такту, его будит идущий следом `kick`. Слов шлюзам и шага
    сервера такое решение не несёт: их по записи ведёт такт."""
    for e in out.emits:
        c.events.emit(e.kind, e.variant, e.fields)
    if out.live:
        with c.mem.lock:
            c.mem.live = True


def run_job(c: Ctx) -> Moment | None:
    if not c.fleet:
        return None
    assert c.slots is not None
    known = {int(s.id) for s in c.slots.list()}
    for slot in c.store.gw_slots():
        if slot not in known:
            c.store.gw_drop(slot)                       # слот снят — его состояние в наборе прочь
    with c.mem.lock:
        kicked, c.mem.kick = c.mem.kick, False
    out = Out()
    if c.host.rolled():
        out.merge(rollback.rolled(c))
    if kicked or outside.needs_tick(c):
        from awgbot.agent.updates._fleet.order import tick
        got = read(c)                                   # одно чтение на такт: и для команд, и для ступени сервера
        if kicked and installing(got):
            with c.mem.lock:
                c.mem.kick = True                       # новых команд посреди установки нет — дело ждёт её конца
        out.merge(tick(c, installing(got), occupied(got)))
    with c.mem.lock:
        live, c.mem.live = c.mem.live, False            # перед исполнением: сбой такта пометку не теряет
    out.live = out.live or live
    process(c, out)
    return _deadline(c)


def _deadline(c: Ctx) -> Moment | None:
    """Ближайший срок, который такт сам видит: ответ шлюза, пропажа шлюза, шаг сервера, повтор догона, конец
    ожидания свободы перед ступенью сервера (между ними занятость опрашивает такт набора по расписанию)."""
    from datetime import timedelta
    found = []
    for slot in c.store.gw_slots():
        st = gw(c, slot)
        for key, seconds in (("at", GW_STEP_MAX_S), ("off_since", LOST_AFTER_S)):
            if st.get(key) and (key == "off_since" or st.get("state") in IN_FLIGHT + ("reverting",)):
                found.append((str(st[key]), seconds))
        if st.get("next_at") and not st.get("final"):
            found.append((str(st["next_at"]), 0))
    r = run(c)
    mark = r.get("server") or {}
    if isinstance(mark, dict) and mark.get("at"):
        found.append((str(mark["at"]), STEP_MAX_S))
    if r.get("busy_at"):
        found.append((str(r["busy_at"]), BUSY_WAIT_S))
    best = None
    for at, seconds in found:
        try:
            when = c.clock.parse(at) + timedelta(seconds=seconds)
        except (TypeError, ValueError):
            continue
        if when > c.clock.now() and (best is None or when < best):
            best = when
    return None if best is None else c.clock.moment(best)


__all__ = ["JOB", "decided", "kick", "process", "progress", "run_job"]
