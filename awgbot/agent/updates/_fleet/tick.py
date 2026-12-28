"""tick.py — такт `updates.fleet` и действия кнопок набора: ход, его слова шлюзам, события, шаг сервера.

Слово хода (`progress`) различает три вещи: шлюз шага в пути (`slot`), на ком и почему ход не удался (`failed_slot`,
`reason` с данными) и кто после отката остался на новой версии, каждый со своей причиной (`stayed`): причина отмены —
не причина оставшегося. У обоих итогов отката — ещё шлюзы, которых он не застал на связи (`absent`): после
отменённого хода вернутся сами, после неудавшегося отката — остались до «🔁 Повторить».

Порядок исполнения итога такта: события (слово хода дополняется — ключ `live` события `fleet_progress`), слова шлюзам
(`slots.say`; фиксация и откат удержания снимают пометку только сданными в сессию; сданная фиксация будит такт
и повторяется приветствием шлюза один раз), затем действие сервера над собой — оно может
перезапустить процесс, поэтому последним. Отказ ступени сервера — откат набора тем же тактом, по строкам слотов,
прочитанным после отказа: действие сервера ждёт сеть и службу хоста, и шлюз, обновлённый последним, за это время
успевает переподключиться. Слова шлюза (`upd_ack`) и приветствие приходят портом `slots.Rider` в потоке слушателя
канала: решение записывается и говорится сразу; слова шлюзам и шаг сервера по записи ведёт такт, разбуженный тут же —
перезапуск между решением и тактом не теряет ни записи, ни событий; слово хода дополнит ближайший такт с делом. В памяти
процесса остаётся одна пометка: слово хода изменилось решением вне такта.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import outcome, outside, plan, rollback, server
from awgbot.agent.updates._fleet.common import (BACK_GRACE_S, GW_STEP_MAX_S, IN_FLIGHT, LOST_AFTER_S, STEP_MAX_S, Emit,
                                                Out, Rec, fresh_back, rec_reason)
from awgbot.agent.updates._fleet.state import gw, installing, occupied, read, run
from awgbot.agent.updates.model import BUSY_WAIT_S, Reason
from awgbot.agent.updates.store import ROLLING_BACK, RUNNING
from awgbot.agent.updates.github.release import plain
from awgbot.proto import events as ev
from awgbot.proto import release as own_release
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.updates")

JOB: Final = "updates.fleet"
_VARIANT: Final = {"running": "step", "rolling_back": "rolling_back", "done": "done", "rolled_back": "rolled_back",
                   "rollback_failed": "rollback_failed"}
_FINAL: Final = ("done", "rolled_back", "rollback_failed")
_LOOPS: Final = 8                                       # отказ ступени — откат тем же тактом, не бесконечно


def progress(c: Ctx, r: Rec, variant: str, rows: plan.Rows) -> Emit:
    """Слово хода; строки слотов — сборщика такта, имя слота — строкой слота без канала."""
    fields: dict[str, object] = {"run": str(r.get("id") or ""), "tag": plain(str(r.get("tag") or ""))}
    if variant in ("started", "step", "rolling_back"):
        n, total = plan.progress(c, r, rows)
        fields["n"], fields["total"] = n, total
    # в откате текущий — тот, кого откатывают: шаг другого шлюза, ещё ждущий ответа, ход уже не ведёт
    going = ("reverting",) if variant == "rolling_back" else IN_FLIGHT + ("reverting",)
    cur = next((s for s in c.store.gw_slots() if gw(c, s).get("run") == r.get("id")
                and gw(c, s).get("state") in going), None)
    if cur is not None and variant in ("step", "rolling_back"):
        fields["slot"] = _place(c, int(cur))
    if variant in ("rolling_back", "rolled_back", "rollback_failed"):
        failed = r.get("failed_on")
        if isinstance(failed, int) and not isinstance(failed, bool):
            fields["failed_slot"] = _place(c, failed)
        why = rec_reason(r.get("reason"))
        if why is not None:
            fields.update(_why_fields(why))
    if variant == "rollback_failed":
        fields["stayed"] = _stayed(c, r)
    if variant in ("rolled_back", "rollback_failed"):
        if variant == "rolled_back" and r.get("restored"):
            fields["restored"] = True
        absent = rollback.absent(c, r, rows())
        if absent:
            fields["absent"] = [_place(c, slot) for slot in absent]
    return Emit(ev.evt_softwareUpdate_fleet_progress, variant, fields)


def _why_fields(why: Reason) -> dict[str, object]:
    """Части причины — одни у причины хода и у причины оставшегося: код, код второго уровня, данные кода, текст системы.
    Поля события собираются в файле его выпуска, поэтому у слов вне хода (`outcome`) функция своя."""
    fields: dict[str, object] = {"reason": why.why}
    if why.code:
        fields["code"] = why.code
    if why.key:
        fields["key"] = why.key
    if why.code == "generation" and why.n:
        fields["generation"] = why.n                     # поколение AmneziaWG выпуска (`n` причины шлюза)
    if why.detail:
        fields["os"] = sys_text(why.detail, OS_TEXT_MAX)
    return fields


def _place(c: Ctx, slot: int) -> dict[str, object]:
    """Ссылка на слот; слот снят — номер без имени."""
    got = outcome.ref(c, slot)
    return got[0] if got is not None else {"id": slot, "name": ""}


def _stayed(c: Ctx, r: Rec) -> list[dict[str, object]]:
    """Кто остался на новой версии (`revert_failed` хода после вердикта), каждый со своей причиной: сервер (тогда он
    один) — его причина в записи хода, — или шлюзы в порядке, в каком не вернулись, — причина в записи шлюза."""
    out: list[dict[str, object]] = []
    for who in r.get("revert_failed") or []:
        if who == "main":
            item: dict[str, object] = {"version": plain(own_release.VERSION)}
            why = rec_reason(r.get("reason_main"))
        else:
            st = rollback.stayed(c, r, int(who)) or {}
            item = {"slot": _place(c, int(who)), "version": plain(str(st.get("target") or r.get("tag") or ""))}
            why = rec_reason(st.get("error"))
        out.append(item | (_why_fields(why) if why is not None else {}))
    return out


def _progress_of(c: Ctx, out: Out, rows: plan.Rows) -> list[Emit]:
    if not (out.live or out.final):
        return []                                       # слово хода не менялось — запись хода не читаем
    r = run(c)
    variant = _VARIANT.get(str(r.get("state") or ""))
    if not r.get("id") or variant is None:
        return []
    if variant in _FINAL:
        return [progress(c, r, variant, rows)] if out.final else []
    return [progress(c, r, variant, rows)] if out.live else []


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


def process(c: Ctx, out: Out, rows: plan.Rows) -> None:
    for _ in range(_LOOPS):
        for e in out.emits + _progress_of(c, out, rows):
            c.events.emit(e.kind, e.variant, e.fields)
        if out.final:
            rollback.told(c)                            # после итога: оборвись процесс между ними, скажет событие
        for slot, kind, body in out.send:
            if not _say(c, slot, kind, body):
                log.info("набор: слоту %s «%s» не ушло — повторю на связи", slot, kind)
                continue
            if kind in ("upd_commit", "upd_revert"):
                if outside.delivered(c, slot, kind, body):
                    kick(c)
        if not out.server:
            return
        rows = plan.once(c)                             # строки до действия сервера — факты до него: дальше читаются
        out = server.act(c, out, rows)                  # заново и только если понадобятся (откат после отказа)


def kick(c: Ctx) -> None:
    """Разбудить такт набора делом: приветствие шлюза, его ответ, кнопка. Такой такт (и первый после старта
    процесса) ведёт набор целиком, а не только при делах, видимых по записям: шлюз без записей в наборе, вышедший на
    связь новее сервера, получает возврат; такт
    по расписанию без дел у шлюзов выходит сразу."""
    with c.mem.lock:
        c.mem.kick = True
    c.timer.wake(JOB)


def decided(c: Ctx, emits: list[Emit], live: bool) -> None:
    """Итог решения вне такта (слово шлюза, приветствие): события — сразу (запись уже изменена, перезапуск до такта
    потерял бы их); «слово хода изменилось» — пометкой такту, его будит идущий следом `kick`. Слов шлюзам и шага
    сервера такое решение не несёт: их по записи ведёт такт."""
    for e in emits:
        c.events.emit(e.kind, e.variant, e.fields)
    if live:
        with c.mem.lock:
            c.mem.live = True


def run_job(c: Ctx) -> Moment | None:
    if not c.fleet:
        return None
    assert c.slots is not None
    slots = None
    held = c.store.gw_slots()
    if held:                                            # записей набора нет — сверять нечего, перечень не читаем
        slots = c.slots.list()
        known = {int(s.id) for s in slots}
        for slot in held:
            if slot not in known:
                c.store.gw_drop(slot)                   # слот снят — его состояние в наборе прочь
    rows = plan.once(c, slots)                          # тот же перечень — и сверке, и строкам такта
    with c.mem.lock:
        kicked, c.mem.kick = c.mem.kick, False
    out = Out()
    if c.host.rolled():
        got = rollback.rolled(c)
        decided(c, got.emits, got.live)                 # сразу: сбой разбора хода ниже унёс бы и событие об откате
    if kicked or outside.needs_tick(c):
        from awgbot.agent.updates._fleet.order import tick
        now = read(c)                                   # одно чтение на такт: и для команд, и для ступени сервера
        if kicked and installing(now):
            with c.mem.lock:
                c.mem.kick = True                       # новых команд посреди установки нет — дело ждёт её конца
        out.merge(tick(c, installing(now), occupied(now), rows))
    with c.mem.lock:
        live, c.mem.live = c.mem.live, False            # после разбора такта: сбой разбора пометку не теряет
    out.live = out.live or live
    process(c, out, rows)
    return _deadline(c)


def _deadline(c: Ctx) -> Moment | None:
    """Ближайший срок, который такт сам видит: ответ шлюза, конец минуты вернувшемуся, пропажа шлюза (в ходе — откат, вне
    хода — очередь за шлюзом без сессии отпускается), шаг сервера, повтор возврата «занятому», конец ожиданий свободы перед шагом (между
    ними занятость опрашивает такт набора по расписанию) и выпуска хода в списке; в откате — концы окон ожидания
    переподключения шлюзов (запись `expect` и окно старта, `order.window_ends`): шлюз, не вернувшийся к концу окна,
    пропускается сразу, а не плановым тактом.
    Каналы для этого не читаются: конец окна будит такт, даже если ждать уже некого, — такт выйдет без дела."""
    from datetime import timedelta
    found = []
    for slot in c.store.gw_slots():
        st = gw(c, slot)
        for key, seconds in (("at", GW_STEP_MAX_S), ("back", BACK_GRACE_S), ("off_since", LOST_AFTER_S)):
            if st.get(key) and (key == "off_since" or st.get("state") in IN_FLIGHT + ("reverting",)):
                if key == "back" and fresh_back(c, st) is None:
                    continue                              # отметка прежнего срока: её минута уже не наступит
                found.append((str(st[key]), seconds))
        if st.get("next_at"):
            found.append((str(st["next_at"]), 0))
    r = run(c)
    mark = r.get("server") or {}
    if isinstance(mark, dict) and mark.get("at"):
        found.append((str(mark["at"]), STEP_MAX_S))
    if r.get("busy_at"):
        found.append((str(r["busy_at"]), BUSY_WAIT_S))
    if r.get("unlisted_at"):
        found.append((str(r["unlisted_at"]), STEP_MAX_S))
    whens = []
    for at, seconds in found:
        try:
            whens.append(c.clock.parse(at) + timedelta(seconds=seconds))
        except (TypeError, ValueError):
            continue
    from awgbot.agent.updates._fleet.order import lost_at, window_ends
    if r.get("state") == RUNNING:
        whens += [lost_at(c, r, int(slot)) for slot in r.get("off") or {}]
    elif r.get("state") == ROLLING_BACK:
        whens += [when for when in window_ends(c, r) if when is not None]
    now = c.clock.now()
    best = min((when for when in whens if when > now), default=None)
    return None if best is None else c.clock.moment(best)


__all__ = ["JOB", "decided", "kick", "process", "progress", "run_job"]
