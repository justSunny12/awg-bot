"""order.py — ход набора вперёд: начало, очередь шлюзов, шаг сервера, ответы шлюзов, фиксация.

Решает такт: что отправить шлюзам, что сделать серверу, что сказать. Такт не ходит в сеть и не шлёт сам. Состояние
записано до того, как действие ушло: перезапуск посреди шага продолжает с записанного, а не повторяет.

Порядок — внутри своей линии всегда шлюзы по одному (резервные, последним активный), затем сервер; условий одной
роли на версию другой нет. Ход фиксируется, только когда сервер на выпуске хода: ступени нет, а сервер ниже его
(выпуск хода стал недостижим после перечитанного списка — `plan.server_step`) — ход откатывается
(`server_apply_failed`, код `changed`), удержания шлюзов возвращают их без сети. Следующий шаг — только по факту предыдущего: шлюз ответил `done` или стал недоступен
(без сессии `LOST_AFTER_S`), сервер — новый процесс вышел на связь (сторож снят). Шлюз на связи, молчащий на
шаг (`common.silent`: `GW_STEP_MAX_S` от команды и `BACK_GRACE_S` от первой сессии после срока, поле `back`), —
неудача шага. Шлюз посреди своей команды вне хода (догон, следование, сданный в сессию возврат — вслед за сервером
или из удержания после отката прошлого хода) ход держит
тем же суждением, что очередь вне хода (`outside.holding`): на связи — пока не признан молчащим, без сессии — не дольше
`LOST_AFTER_S` от обрыва; ни команды хода другому шлюзу, ни ступени сервера — два обновления разом шлюз не примет, а
«по одному» касается и шлюзов, и сервера. Пока идёт установка (`update.state().busy`), новых команд шлюзам такт не шлёт;
ступень сервера ждёт, пока установщик свободен и заданий службы хоста нет (`server.held`).

После перезапуска сервера посреди хода (и вперёд, и в откате) ход сначала ждёт переподключения шлюзов (`awaited`):
после своего шага — бывших на связи участников по записи `expect` (`LOST_AFTER_S`), без неё или исчерпав её — всех,
кто участвовал бы, будь на связи, первые `START_GRACE_S` жизни процесса. Не вернувшийся к концу окна судится как
обычно: недоступный ход не держит.

Ответ шлюза вперёд (`accepted`, `done`, неудачи) на команду, откат которой уже сдан или рассужен (`reverting`,
`reverted`, `revert_failed`), — устаревший: новая команда всегда с новым номером, а откат идёт тем же; решение об откате
итог шага отменяет, свой ответ у отката будет. Он записи не трогает — иначе ответ, обогнавший откат, вернул бы запись к
шагу и откат ушёл бы заново, а повторная доставка ответов после обрыва сессии стёрла бы суждение и повторила слово «не
вернулся». Повтор того же итога вперёд (`done`, неудача, `accepted` той же ступени) — тоже без записи и слов: шлюз
отвечает на повтор слова тем же номером, пока прежний ответ лежит в его очереди, а второе «догнал» или «не обновился»,
лишний счёт повторов и шаг хода дважды были бы ложью, `accepted` же продлевал бы срок ответа каждой новой сессией.
Ответ, не тронувший запись, такт не будит. Ответ `accepted` или `done` на шаг последнего хода, который уже откачен,
возвращает записи удержание: шаг хода всегда даётся с ним, а сняла его догадка такта «откат сюда не дошёл» (`outside`) —
ответ её опровергает (удержание, снятое сданной фиксацией, не возвращается: его у шлюза нет); дальше обычный откат из
удержания тем же номером, без слова.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import outcome, outside, plan, rollback, server
from awgbot.agent.updates._fleet.common import (FAILURES, IN_FLIGHT, LOST_AFTER_S, NO_ANSWER, START_GRACE_S, Out, Rec,
                                                Send, new_id, now_iso, silent, since, started, upd_body, v_, why_rec)
from awgbot.agent.updates._fleet.state import gw, gw_set, run, run_set
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.model import CHANGED, Reason
from awgbot.agent.updates.store import DONE, ROLLED_BACK, ROLLING_BACK, RUNNING
from awgbot.agent.wire.gwchan.reasons import parse_reason
from awgbot.proto import release as own_release

log = logging.getLogger("awgbot.agent.updates")

_JUDGED = ("reverted", "revert_failed")               # откат команды рассужен
_REVERT = ("reverting",) + _JUDGED                     # откат команды сдан или рассужен


def draft(c: Ctx, tgt: Release) -> Rec:
    """Запись нового хода к `tgt`, ещё не записанная: по ней слово старта считается до записи."""
    return {"id": new_id(), "tag": tgt.tag, "prev": v_(own_release.VERSION),
            "digest": f"sha256:{tgt.sha256}" if tgt.sha256 else "", "why": "button", "at": now_iso(c),
            "state": RUNNING, "steps": [], "undo": 0, "failed_on": "", "reason": "", "revert_failed": []}


def begin(c: Ctx, r: Rec) -> str:
    """Записать ход `r` из `draft` (замок — у вызывающего); ответ — номер хода. Запись заменяет прежнюю целиком:
    откатившийся ход закрывается этой же записью."""
    run_set(c, r)
    log.info("набор: ход до %s начат", r["tag"])
    return str(r["id"])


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
        if st.get("run") != r["id"]:
            if outside.holding(c, g, st):
                if wait_note(c, r, {"why": "outside", "slot": g["slot"], "target": outside.heading(st)}):
                    out.live = True
                return out
            continue
        if st.get("state") not in IN_FLIGHT:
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
    for g in rows:                                        # по порядку хода: резервные, активный последним
        if not g["participant"]:
            continue
        st = gw(c, g["slot"])
        if st.get("run") == r["id"] and st.get("state") in ("done", "lost") + FAILURES:
            continue
        if not plan.behind(g["version"], tgt.version):
            continue                                      # на выпуске хода или новее его: вниз не ведём
        if busy:
            return out                                    # идёт установка — новых команд не шлём
        out.send.append(command(c, r, g, tgt, why="fleet", hold=True))
        out.live = True
        return out
    step = plan.server_step(c, tgt, aim.ceiling(c))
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
    if plan.behind(own_release.VERSION, tgt.version):
        # ступени нет, а сервер ниже выпуска хода: выпуск стал недостижим (список перечитан после старта) —
        # фиксация сняла бы удержания при сервере на прежней версии; парк возвращается целиком
        log.warning("набор: ход до %s — выпуск хода серверу больше недостижим, ход откатывается", r.get("tag"))
        return rollback.begin(c, r, out, "main", Reason(why="server_apply_failed", code=CHANGED))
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


class Awaited(NamedTuple):
    """Кого ход ждёт и до какого момента; `record` — ждём по записи `expect` (свой шаг), а не по окну старта."""
    slots: list[int]
    until: datetime
    record: bool


def window_ends(c: Ctx, r: Rec) -> tuple[datetime | None, datetime]:
    """Концы окон ожидания переподключения: записи `expect` и старта. Запись — `LOST_AFTER_S` от позднего из двух
    моментов, планирование шага и запуск этого процесса (ступень с ядром длится минуты, и окно от планирования истекало
    бы раньше, чем шлюзы успели бы переподключиться); записи нет или момент планирования не разобран — `None`. Старт —
    `started + START_GRACE_S`. Одна формула и суждению (`awaited`), и будильнику такта."""
    record = None
    if r.get("expect"):
        try:
            begin_at = max(c.clock.parse(str(r.get("expect_at") or "")), started(c))
            record = begin_at + timedelta(seconds=LOST_AFTER_S)
        except (TypeError, ValueError):
            record = None
    return record, started(c) + timedelta(seconds=START_GRACE_S)


def _by_record(c: Ctx, r: Rec, each: plan.Rows) -> Awaited | None:
    """По записи `expect` (`window_ends`). Момент планирования не разобран — окно от «сейчас», как и было."""
    if not r.get("expect"):
        return None
    until = window_ends(c, r)[0] or c.clock.now() + timedelta(seconds=LOST_AFTER_S)
    if until <= c.clock.now():
        return None
    left = _left(r, each())
    return Awaited(left, until, True) if left else None


def _by_start(c: Ctx, r: Rec, each: plan.Rows) -> Awaited | None:
    """Окно старта: первые `START_GRACE_S` жизни процесса — любой идущий ход (перезапуск посреди хода не своим шагом:
    сбой, перезагрузка, ручной перезапуск — главный случай). Сессий на старте ещё нет ни у кого, и судить шлюзы
    недоступными в первые секунды — суждение без факта. Ждём слоты, которые участвовали бы, будь они на связи (своя
    линия, сборка из выпуска), до конца окна (`window_ends`); ничего не пишется — окно считается от запуска процесса."""
    until = window_ends(c, r)[1]
    if until <= c.clock.now():
        return None
    left = [int(g["slot"]) for g in each() if g["usable"] and g["release"] and not g["online"]]
    return Awaited(left, until, False) if left else None


def awaited(c: Ctx, r: Rec, each: plan.Rows) -> Awaited | None:
    """Кого ход ждёт после перезапуска сервера и до какого момента; не ждёт — `None`. Сначала — запись `expect`;
    без неё или исчерпав её — окно старта. Строки слотов (`each` — сборщик) читаются, только если какое-то окно
    не кончилось."""
    return _by_record(c, r, each) or _by_start(c, r, each)


def expect_view(c: Ctx, r: Rec, each: plan.Rows) -> tuple[list[int], Any] | None:
    """`awaited` для плана: кого ждём и момент конца окна."""
    got = awaited(c, r, each)
    return None if got is None else (got.slots, c.clock.moment(got.until))


def expecting(c: Ctx, r: Rec, rows: list[Rec]) -> bool:
    """Ждём ли переподключения шлюзов (`awaited`); исчерпанная запись `expect` снимается."""
    got = awaited(c, r, lambda: rows)
    if r.get("expect") and (got is None or not got.record):
        r["expect"], r["expect_at"] = [], ""
        run_set(c, r)
    return got is not None


def command(c: Ctx, r: Rec, g: Rec, tgt: Release, *, why: str, hold: bool, tries: int = 0) -> Send:
    """Команда `upd` шлюзу и его состояние «sent»."""
    st: Rec = {"id": new_id(), "run": r.get("id", "") if r else "", "target": tgt.tag,
               "prev": v_(g["version"]) if g["version"] else "", "state": "sent", "step": "", "error": "",
               "why": why, "hold": hold, "at": now_iso(c), "digest": f"sha256:{tgt.sha256}" if tgt.sha256 else "",
               "tries": tries}
    gw_set(c, g["slot"], st)
    return (g["slot"], "upd", upd_body(st))


def commit(c: Ctx, r: Rec, out: Out, rows: list[Rec]) -> Out:
    """Все доступные на выпуске хода — фиксация: прежнее у хостов прочь — и у шлюза, не вернувшегося в отменённом
    ходе и в этом уже стоявшего на выпуске (`outside.leftover`), и у сервера, даже если его шага в ходе не было (после
    неудавшегося отката он стоит на выпуске с удержанием; нечего снимать — установщик выходит сразу)."""
    r["state"] = DONE
    r["at"] = r["commit_at"] = now_iso(c)                 # фиксация сервера записана до действия
    run_set(c, r)
    for g in rows:
        st = gw(c, g["slot"])
        if st.get("run") == r["id"] and st.get("hold") and st.get("state") == "done" and g["online"]:
            out.send.append((g["slot"], "upd_commit", {"id": st["id"]}))
            st["pending"] = "upd_commit"                  # удержание снимет только сданная в сессию фиксация
            gw_set(c, g["slot"], st)
            continue
        left = outside.leftover(c, g, st, parse_version(str(r["tag"])) or ())
        if left is not None:
            out.send.append(left)
    out.server = "commit"
    out.live = out.final = True
    log.info("набор: ход до %s зафиксирован", r.get("tag"))
    return out


def ack(c: Ctx, slot: int, body: Rec) -> Out | None:
    """`upd_ack` шлюза: записать итог; неудача доступного шлюза в ходе — откат набора; вне хода — повторы.
    Незнакомое состояние (более новый выпуск линии) — пропуск. Запись не тронута — `None`: такт будить незачем."""
    with c.mem.lock:
        out = Out()
        st = gw(c, slot)
        if not st or str(body.get("id") or "") != st.get("id"):
            return None                                   # чужая или устаревшая команда
        state = str(body.get("state") or "")
        if state not in ("accepted", "done", "reverted", "revert_failed") + FAILURES:
            return None
        was = str(st.get("state") or "")                  # до суждения: слово «не вернулся» — только на переходе
        if was in _REVERT and state not in _JUDGED:
            return None                                   # ответ вперёд после сданного или рассуженного отката
        step = str(body.get("step") or st.get("step") or "")[:32]
        if was == state and (state in ("done",) + FAILURES or (state == "accepted" and step == st.get("step"))):
            return None                                   # повтор того же ответа вперёд
        st["state"] = state
        st["step"] = step
        why = body.get("why")
        reason = None
        if why is not None:
            parsed = parse_reason("upd", why)
            reason = Reason(why="gateway", code=parsed.c[:32], detail=parsed.d, key=parsed.k[:32], n=parsed.n)
        elif state == "revert_failed":
            reason = Reason(why="gateway")                # шлюз ответил — «молчал» уже неправда; кода нет
        st["error"] = why_rec(reason) if reason is not None else ""
        st["at"] = now_iso(c)
        st["off_since"] = ""
        r = run(c)
        mine = bool(st.get("run")) and st["run"] == r.get("id")
        if mine and r.get("state") == ROLLED_BACK and state in ("accepted", "done") and not st.get("committed"):
            st["hold"] = True                             # шлюз всё же ведёт шаг откаченного хода — прежнее у него
        gw_set(c, slot, st)
        out.live = True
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
            out.merge(outcome.outside_ack(c, slot, st, state, was=was, version=str(body.get("version") or "")))
        return out


__all__ = ["ack", "begin", "command", "commit", "expect", "expect_view", "expecting", "tick", "wait_note",
           "window_ends"]
