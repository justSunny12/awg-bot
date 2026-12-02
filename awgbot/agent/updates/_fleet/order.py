"""order.py — ход набора вперёд: начало, очередь шлюзов, шаг сервера, ответы шлюзов, фиксация.

Решает такт: что отправить шлюзам, что сделать серверу, что сказать. Такт не ходит в сеть и не шлёт сам. Состояние
записано до того, как действие ушло: перезапуск посреди шага продолжает с записанного, а не повторяет.

Порядок — внутри своей линии всегда шлюзы по одному (резервные, последним активный), затем сервер; условий одной
роли на версию другой нет. Следующий шаг — только по факту предыдущего: шлюз ответил `done` или стал недоступен
(без сессии `LOST_AFTER_S`), сервер — новый процесс вышел на связь (сторож снят). Шлюз на связи, молчащий на
шаг (`common.silent`: `GW_STEP_MAX_S` от команды и `BACK_GRACE_S` от первой сессии после срока, поле `back`), —
неудача шага. Команда вне хода (догон, следование), ещё в пути у шлюза на связи, ход держит, пока шлюз не признан
молчащим: два обновления разом шлюз не примет. Пока идёт установка (`update.state().busy`), новых команд шлюзам такт не шлёт;
ступень сервера ждёт, пока установщик свободен и заданий службы хоста нет (`server.held`).
"""
from __future__ import annotations

import logging
from typing import Any

from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import outside, plan, rollback, server
from awgbot.agent.updates._fleet.common import (FAILURES, IN_FLIGHT, LOST_AFTER_S, NO_ANSWER, Out, Rec, Send, new_id,
                                                now_iso, silent, since, started, upd_body, v_, why_rec)
from awgbot.agent.updates._fleet.state import gw, gw_set, release_set, run, run_set
from awgbot.agent.updates.github.release import Release
from awgbot.agent.updates.model import Reason
from awgbot.agent.updates.store import DONE, ROLLING_BACK, RUNNING
from awgbot.agent.wire.gwchan.reasons import parse_reason
from awgbot.proto import release as own_release

log = logging.getLogger("awgbot.agent.updates")


def begin(c: Ctx, tgt: Release) -> str:
    """Новый ход к `tgt` (замок — у вызывающего); ответ — номер хода."""
    rid = new_id()
    run_set(c, {"id": rid, "tag": tgt.tag, "prev": aim.release(c), "main_prev": v_(own_release.VERSION),
                "digest": f"sha256:{tgt.sha256}" if tgt.sha256 else "", "why": "button", "at": now_iso(c),
                "state": RUNNING, "steps": [], "undo": 0, "failed_on": "", "reason": "", "revert_failed": []})
    log.info("набор: ход до %s начат", tgt.tag)
    return rid


def tick(c: Ctx, busy: bool, why: str | None, rows: plan.Rows) -> Out:
    """Следующий шаг набора по фактам; вне хода — догон и следование шлюзов за выпуском набора и повтор фиксации
    сервера. `busy` — идёт установка, `why` — чем занято перед ступенью сервера (`state.occupied`): одно чтение
    такта; `rows` — сборщик строк слотов этого такта. Ход, ушедший в откат этим же тактом, откатывается им же."""
    with c.mem.lock:
        r = run(c)
        if r.get("state") == RUNNING:
            out = _forward(c, r, Out(), busy, why, rows)
            return rollback.backward(c, r, out, rows) if r.get("state") == ROLLING_BACK else out
        if r.get("state") == ROLLING_BACK:
            return rollback.backward(c, r, Out(), rows)
        return server.commit_due(c, r, outside.outside(c, r, Out(), busy, rows))


def _forward(c: Ctx, r: Rec, out: Out, busy: bool, why: str | None, each: plan.Rows) -> Out:
    if server.wait(c, r, out, each):
        return out                                        # сервер посреди своего шага — ждём факта
    tgt = aim.release_of(c, str(r.get("tag") or ""))
    if tgt is None:
        wait_note(c, r, {"why": "releases"})
        return out
    rows = each()                                         # не раньше: сервер посреди шага каналов не читает
    for g in rows:                                        # шаг шлюза в пути: ждём ответа или признаём недоступным
        st = gw(c, g["slot"])
        if st.get("state") not in IN_FLIGHT:
            continue
        if st.get("run") != r["id"]:
            if g["online"] and not silent(c, st, g):
                wait_note(c, r, {"why": "outside", "slot": g["slot"], "target": str(st.get("target") or "")})
                return out
            continue
        if g["online"]:
            if st.get("off_since"):
                st["off_since"] = ""
                gw_set(c, g["slot"], st)
            if silent(c, st, g):
                st["state"], st["error"] = "failed", why_rec(NO_ANSWER)
                gw_set(c, g["slot"], st)
                return rollback.begin(c, r, out, int(g["slot"]), NO_ANSWER)
            return out
        if not st.get("off_since"):
            st["off_since"] = now_iso(c)
            gw_set(c, g["slot"], st)
            return out
        if since(c, str(st["off_since"])) < LOST_AFTER_S:
            return out
        st["state"], st["lost_from"] = "lost", st.get("state") or ""
        gw_set(c, g["slot"], st)
        out.live = True
        log.info("набор: шлюз слота %s пропал посреди обновления — ход идёт дальше", g["slot"])
    if expecting(c, r, rows):
        if wait_note(c, r, {"why": "reconnect"}):
            out.live = True
        return out
    wait_note(c, r, {})
    gw_tgt = plan.gw_target(c, tgt.tag)
    if gw_tgt is not None:
        for g in rows:                                    # по порядку хода: резервные, активный последним
            if not g["participant"]:
                continue
            st = gw(c, g["slot"])
            if st.get("run") == r["id"] and st.get("state") in ("done", "lost") + FAILURES:
                continue
            if not plan.behind(g["version"], gw_tgt.version):
                continue                                  # на выпуске набора или новее его: вниз не ведём
            if busy:
                return out                                # идёт установка — новых команд не шлём
            out.send.append(command(c, r, g, gw_tgt, why="fleet", hold=True))
            out.live = True
            return out
    step = plan.server_step(c, tgt)
    if step is not None:
        if server.held(c, r, out, why):
            return out                                    # занято — ступень не начата, ждём свободы
        r["steps"].append(["main", step.tag])
        r["undo"] = len(r["steps"])
        expect(c, r, rows)
        server.mark(c, r, "apply", step.tag)              # до установщика: второй такт его не повторит
        run_set(c, r)
        out.server, out.step, out.live = "apply", step, True
        return out
    return commit(c, r, out, rows)


def wait_note(c: Ctx, r: Rec, why: Rec) -> bool:
    """Почему ход стоит — в память процесса и строкой журнала при смене причины; `True` — причина сменилась."""
    key = str(r.get("id") or "")
    if c.mem.waits.get(key) == why:
        return False
    c.mem.waits[key] = why
    if why:
        log.info("набор: ход до %s ждёт: %s", r.get("tag") or "?", why)
    return True


def expect(c: Ctx, r: Rec, rows: list[Rec]) -> None:
    """Сервер перезапускается своим шагом: участники, доступные сейчас, переподключатся к новому процессу — их
    ждём (факт — их приветствие), не дольше `LOST_AFTER_S`; без этого новый процесс счёл бы их недоступными."""
    r["expect"] = [g["slot"] for g in rows if g["participant"]]
    r["expect_at"] = now_iso(c)


def _left(r: Rec, rows: list[Rec]) -> list[int]:
    waited = [int(x) for x in r.get("expect") or []]
    online = {g["slot"] for g in rows if g["online"]}
    return [x for x in waited if x not in online and any(g["slot"] == x for g in rows)]


def expect_view(c: Ctx, r: Rec, each: plan.Rows) -> tuple[list[int], Any] | None:
    """Кого ход ждёт после перезапуска сервера и до какого момента; не ждёт — `None`. Окно — от позднего из двух
    моментов (планирование шага, запуск этого процесса). Строки слотов (`each` — сборщик) читаются, только если
    ходу есть кого ждать и окно не кончилось."""
    if not r.get("expect"):
        return None
    try:
        begin_at = max(c.clock.parse(str(r.get("expect_at") or "")), started(c))
    except (TypeError, ValueError):
        begin_at = c.clock.now()
    from datetime import timedelta
    until = begin_at + timedelta(seconds=LOST_AFTER_S)
    if until <= c.clock.now():
        return None
    left = _left(r, each())
    return (left, c.clock.moment(until)) if left else None


def expecting(c: Ctx, r: Rec, rows: list[Rec]) -> bool:
    """Ждём ли переподключения шлюзов: окно считается от запуска этого процесса, не от планирования шага —
    ступень с ядром длится минуты, и окно от планирования истекало бы раньше, чем шлюзы успели бы
    переподключиться."""
    if not r.get("expect"):
        return False
    alive = (c.clock.now() - started(c)).total_seconds()
    if _left(r, rows) and min(since(c, str(r.get("expect_at") or "")), alive) < LOST_AFTER_S:
        return True
    r["expect"], r["expect_at"] = [], ""
    run_set(c, r)
    return False


def command(c: Ctx, r: Rec, g: Rec, tgt: Release, *, why: str, hold: bool, tries: int = 0) -> Send:
    """Команда `upd` шлюзу и его состояние «sent»."""
    st: Rec = {"id": new_id(), "run": r.get("id", "") if r else "", "target": tgt.tag,
               "prev": v_(g["version"]) if g["version"] else "", "state": "sent", "step": "", "error": "",
               "why": why, "hold": hold, "at": now_iso(c), "digest": f"sha256:{tgt.sha256}" if tgt.sha256 else "",
               "tries": tries}
    gw_set(c, g["slot"], st)
    return (g["slot"], "upd", upd_body(st))


def commit(c: Ctx, r: Rec, out: Out, rows: list[Rec]) -> Out:
    """Все доступные на выпуске хода — фиксация: прежнее у хостов прочь; выпуск набора — тег хода."""
    r["state"] = DONE
    r["at"] = now_iso(c)
    run_set(c, r)
    release_set(c, str(r.get("tag") or ""))
    for g in rows:
        st = gw(c, g["slot"])
        if st.get("run") == r["id"] and st.get("hold") and st.get("state") == "done" and g["online"]:
            out.send.append((g["slot"], "upd_commit", {"id": st["id"]}))
            st["pending"] = "upd_commit"                  # удержание снимет только сданная в сессию фиксация
            gw_set(c, g["slot"], st)
    if any(s[0] == "main" for s in r.get("steps") or []):
        out.server = "commit"
    out.live = out.final = True
    log.info("набор: ход до %s зафиксирован", r.get("tag"))
    return out


def ack(c: Ctx, slot: int, body: Rec) -> Out:
    """`upd_ack` шлюза: записать итог; неудача доступного шлюза в ходе — откат набора; вне хода — повторы.
    Незнакомое состояние (более новый выпуск линии) — пропуск."""
    with c.mem.lock:
        out = Out()
        st = gw(c, slot)
        if not st or str(body.get("id") or "") != st.get("id"):
            return out                                    # чужая или устаревшая команда
        state = str(body.get("state") or "")
        if state not in ("accepted", "done", "reverted", "revert_failed") + FAILURES:
            return out
        st["state"] = state
        st["step"] = str(body.get("step") or st.get("step") or "")[:32]
        why = body.get("why")
        reason = None
        if why is not None:
            parsed = parse_reason("upd", why)
            reason = Reason(why="gateway", code=parsed.c[:32], detail=parsed.d)
        st["error"] = why_rec(reason) if reason is not None else ""
        st["at"] = now_iso(c)
        st["off_since"] = ""
        gw_set(c, slot, st)
        out.live = True
        r = run(c)
        mine = bool(st.get("run")) and st["run"] == r.get("id")
        if mine and r.get("state") == RUNNING:
            if state == "done":
                r["steps"].append(["gw", int(slot), st["target"]])
                r["undo"] = len(r["steps"])
                run_set(c, r)
            elif state in FAILURES:
                return rollback.begin(c, r, out, int(slot), reason or Reason(why="gateway", code=state))
        elif mine and r.get("state") == ROLLING_BACK:
            if state in ("reverted", "revert_failed"):
                rollback.revert_answered(c, r, int(slot), state)
        elif not st.get("run") or state in ("reverted", "revert_failed"):
            out.merge(outside.outside_ack(c, slot, st, state))
        return out


__all__ = ["ack", "begin", "command", "commit", "expect", "expect_view", "expecting", "tick", "wait_note"]
