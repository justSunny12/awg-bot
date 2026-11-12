"""_order.py — ход набора вперёд: старт, шаг сервера, очередь шлюзов, ответы
шлюзов, фиксация.

Решает такт (`tick`): его зовут слушатель канала (hello шлюза, ответ
`upd_ack`, такт живости) и старт процесса. Такт не ходит в сеть и не шлёт сам:
отдаёт, что отправить шлюзам (`Out.send`), что сделать серверу (`server`:
«apply» со ступенью, «commit», «revert»), что сказать администратору (`facts`) и
надо ли перерисовать живое сообщение (`live`). Состояние записано ДО того, как
действие ушло: перезапуск посреди шага продолжает с записанного, а не повторяет.

Порядок: сначала сервер, затем шлюзы по одному — резервные, последним
активный; выпуску сервера нужны новые шлюзы (`needs_gw`) — сначала шлюзы.
Следующий шаг — только по факту предыдущего: шлюз ответил `done` или стал
недоступен (без сессии 15 минут), сервер — новый процесс вышел на связь
(сторож обновления снят, отметка жизни есть). Шлюз на связи без ответа
полчаса — неудача шага. Команда вне хода (догон, следование), ещё в пути у
шлюза на связи, ход держит: два обновления разом агент не примет.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from awgbot.agent.updates.fleet import _outside, _plan, _rollback
from awgbot.agent.updates.fleet._common import (ACTIVE_RUN, DONE, FAILURES, GW_STEP_MAX_S, IN_FLIGHT, LOST_AFTER_S,
                                                ROLLING_BACK, RUNNING, Out, Rec, new_id, now_iso, shift, since,
                                                upd_body, v_, wait_rec, why_rec)
from awgbot.agent.updates.github.release import parse_version
from awgbot.agent.updates.model import Reason

if TYPE_CHECKING:
    from awgbot.agent.updates.fleet.ops import Fleet

# имя журнала — прежнее: по нему строки набора узнают в журнале службы
log = logging.getLogger("awgbot.fleet")

NO_ANSWER = Reason(why="gw_no_answer")
NEEDS_GW = Reason(why="needs_gw")


# ── старт ────────────────────────────────────────────────────────────────────

def start(f: Fleet, tag: str) -> str:
    """«⬆️ Обновить»: начать ход к tag. Пусто — начат; иначе код: идёт ход,
    цель сменилась, обновлять не на что, смена ключей или сопряжение. Отказ
    резерва — `ReserveRefused` порта (код и прежние слова)."""
    f.p.reserve.refuse_if_away()
    f.p.reserve.refuse_update_if_waiting()               # ждём правки бота на резерве или свой хвост
    with f.p.memory.lock():
        run = f.p.hooks.run()
        if run.get("state") in ACTIVE_RUN:
            return "running"
        tgt = _plan.target(f)
        if tgt is None:
            return "nothing"
        if tgt.tag != tag:
            return "changed"
        if links_busy(f):
            return "links"                                # смена ключей линка или сопряжение: ход — после их конца
        f.run_set({
            "id": new_id(), "tag": tgt.tag, "prev": _plan.release(f),
            "main_prev": v_(f.p.setup.installed()),
            "digest": f"sha256:{tgt.sha256}" if tgt.sha256 else "",
            "why": "button", "at": now_iso(f), "state": RUNNING, "steps": [], "undo": 0,
            "failed_on": "", "reason": "", "revert_failed": [], "msg": []})
        log.info("набор: ход до %s начат", tgt.tag)
        return ""


def links_busy(f: Fleet) -> bool:
    """Идёт смена ключей линка (ручная или ради I1) или сопряжение: ход
    набора их ждёт — как и они ждут ход (перезапуск агента посреди
    переключения ключей сжёг бы попытку)."""
    if any(f.p.slots.rekey_active(gw.id) for gw in f.p.slots.rows()):
        return True
    return f.p.slots.join_active()


def set_message(f: Fleet, chat: int, message: int) -> None:
    with f.p.memory.lock():
        run = f.p.hooks.run()
        if run:
            run["msg"] = [int(chat), int(message)]
            f.run_set(run)


# ── такт ─────────────────────────────────────────────────────────────────────

def tick(f: Fleet) -> Out:
    """Следующий шаг набора по фактам. Вне хода — догон и следование
    шлюзов за выпуском набора."""
    with f.p.memory.lock():
        out = Out()
        run = f.p.hooks.run()
        if run.get("state") == RUNNING:
            return _forward(f, run, out)
        if run.get("state") == ROLLING_BACK:
            return _rollback.backward(f, run, out)
        return _outside.outside(f, run, out)


def _forward(f: Fleet, run: Rec, out: Out) -> Out:
    if f.p.hooks.server_wait(run, out):
        return out                                        # сервер посреди своего шага — ждём факта
    tgt = _plan.release_of(f, str(run.get("tag") or ""))
    if tgt is None:
        wait_note(f, run, wait_rec("releases"))
        return out
    gws = _plan.gateways(f)
    # шаг шлюза в пути: ждём его ответа или признаём недоступным
    for g in gws:
        st = f.slot(g["slot"])
        if st.get("state") not in IN_FLIGHT:
            continue
        if st.get("run") != run["id"]:
            # команда вне хода у шлюза на связи — ждём её итога (второй агент не примет)
            if g["online"] and since(f, str(st.get("at") or "")) < GW_STEP_MAX_S:
                wait_note(f, run, wait_rec("outside", int(g["slot"]), str(g["name"]), str(st.get("target") or "")))
                return out
            continue
        if g["online"]:
            if st.get("off_since"):
                st["off_since"] = ""
                f.slot_set(g["slot"], st)
            if since(f, str(st.get("at") or "")) >= GW_STEP_MAX_S:
                st["state"], st["error"] = "failed", why_rec(NO_ANSWER)
                f.slot_set(g["slot"], st)
                return _rollback.begin(f, run, out, int(g["slot"]), NO_ANSWER)
            return out
        if not st.get("off_since"):
            st["off_since"] = now_iso(f)
            f.slot_set(g["slot"], st)
            return out
        if since(f, st["off_since"]) < LOST_AFTER_S:
            return out
        st["state"], st["lost_from"] = "lost", st.get("state") or ""
        f.slot_set(g["slot"], st)
        out.live = True
        log.info("набор: «%s» пропал посреди обновления — ход идёт дальше", g["name"])
    if expecting(f, run, gws):
        # новый процесс сервера: живое сообщение — по фактам (сервер обновлён, шлюз ждёт связи),
        # а не прежним «сервер обновляется» до конца ожидания
        if wait_note(f, run, wait_rec("reconnect")):
            out.live = True
        return out
    wait_note(f, run, {})
    step, needs_gw = _plan.server_step(f, tgt)
    if step is not None:
        run["steps"].append(["main", step.tag])
        run["undo"] = len(run["steps"])
        expect(f, run, gws)
        f.p.hooks.server_mark(run, "apply", step.tag)    # до апдейтера: второй такт его не повторит
        f.run_set(run)
        out.server, out.step, out.live = "apply", step, True
        return out
    gw_tgt = _plan.gw_target(f, tgt.tag)
    queue = []
    if gw_tgt is not None:
        for g in gws:                                     # по порядку хода: резервные, активный последним
            if not g["participant"]:
                continue
            st = f.slot(g["slot"])
            if st.get("run") == run["id"] and st.get("state") in ("done", "lost") + FAILURES:
                continue
            if parse_version(g["version"]) == gw_tgt.version:
                continue
            queue.append(g)
    if queue:
        g = queue[0]
        out.send.append(command(f, run, g, gw_tgt, why="fleet", hold=True))
        out.live = True
        return out
    if needs_gw:
        # шлюзы на своей версии, а ступени сервера всё нет — выпуск ему недоступен
        return _rollback.begin(f, run, out, "main", NEEDS_GW)
    return commit(f, run, out)


def wait_note(f: Fleet, run: Rec, why: Rec) -> bool:
    """Тихое ожидание хода — одной строкой в журнал при смене причины:
    иначе зависший ход по журналу неотличим от ожидания. Причина — кодом
    (`wait_rec`, пусто — не стоит), слова строки журнала — порта слов.
    True — причина сменилась."""
    noted = f.p.memory.wait_noted()
    key = str(run.get("id") or "")
    if noted.get(key) == why:
        return False
    noted[key] = why
    if why:
        log.info("набор: ход до %s ждёт: %s", run.get("tag") or "?", f.p.words.wait(why))
    return True


def expect(f: Fleet, run: Rec, gws: list[Rec]) -> None:
    """Сервер перезапускается своим шагом: доступные сейчас участники
    переподключатся к новому процессу — их ждём (факт — их hello), не
    дольше LOST_AFTER_S; без этого новый процесс счёл бы их недоступными
    и зафиксировал набор без них."""
    run["expect"] = [g["slot"] for g in gws if g["participant"]]
    run["expect_at"] = now_iso(f)


def expect_view(f: Fleet, run: Rec, gws: list[Rec]) -> Rec:
    """Кого ход ждёт после перезапуска сервера и до какого момента (ISO): {slots, until};
    не ждёт — пусто. Окно — то же, что у `expecting`: от позднего из двух моментов
    (планирование шага, запуск этого процесса) LOST_AFTER_S."""
    waited = [int(x) for x in run.get("expect") or []]
    online = {g["slot"] for g in gws if g["online"]}
    left = [x for x in waited if x not in online and any(g["slot"] == x for g in gws)]
    if not left:
        return {}
    try:
        begin = max(f.clock.parse(str(run.get("expect_at") or "")), f.p.memory.started())
    except ValueError:
        begin = f.clock.now()                             # как `since`: момент не разобран — окно только началось
    until = shift(begin, LOST_AFTER_S)
    if until <= f.clock.now():
        return {}
    return {"slots": left, "until": f.clock.moment(until)}


def expecting(f: Fleet, run: Rec, gws: list[Rec]) -> bool:
    """Ждём ли ещё переподключения шлюзов после перезапуска сервера. Окно
    считается от запуска этого процесса, не от планирования шага: ступень
    с ядром длится минуты, и окно от планирования истекало бы раньше, чем
    шлюзы успели бы переподключиться к новому процессу."""
    waited = [int(x) for x in run.get("expect") or []]
    if not waited:
        return False
    online = {g["slot"] for g in gws if g["online"]}
    left = [x for x in waited if x not in online and any(g["slot"] == x for g in gws)]
    alive = f.clock.now().timestamp() - f.p.memory.started().timestamp()
    if left and min(since(f, str(run.get("expect_at") or "")), alive) < LOST_AFTER_S:
        return True
    run["expect"], run["expect_at"] = [], ""
    f.run_set(run)
    return False


def command(f: Fleet, run: Rec, g: Rec, tgt: Any, *, why: str, hold: bool, tries: int = 0) -> tuple[int, str, Rec]:
    """Команда `upd` шлюзу и его состояние «sent»."""
    st = {"id": new_id(), "run": run.get("id", "") if run else "", "target": tgt.tag,
          "prev": v_(g["version"]) if g["version"] else "", "state": "sent",
          "step": "", "error": "", "why": why, "hold": hold, "at": now_iso(f),
          "digest": f"sha256:{tgt.sha256}" if tgt.sha256 else "", "tries": tries}
    f.slot_set(g["slot"], st)
    return (g["slot"], "upd", upd_body(st))


def commit(f: Fleet, run: Rec, out: Out) -> Out:
    """Все доступные на выпуске хода — фиксация: прежнее у хостов прочь;
    выпуск набора — тег хода (ключ пишет только фиксация)."""
    run["state"] = DONE
    run["at"] = now_iso(f)
    f.run_set(run)
    _outside.release_set(f, str(run.get("tag") or ""))
    for g in _plan.gateways(f):
        st = f.slot(g["slot"])
        if st.get("run") == run["id"] and st.get("hold") and st.get("state") == "done" and g["online"]:
            out.send.append((g["slot"], "upd_commit", {"id": st["id"]}))
            st["pending"] = "upd_commit"                  # удержание снимет только сданная в сокет фиксация
            f.slot_set(g["slot"], st)
    if any(s[0] == "main" for s in run.get("steps") or []):
        out.server = "commit"
    out.live = out.final = True
    log.info("набор: ход до %s зафиксирован", run.get("tag"))
    return out


# ── ответы шлюзов ────────────────────────────────────────────────────────────

def ack(f: Fleet, slot: int, msg: Rec) -> Out:
    """`upd_ack` шлюза: записать итог; неудача доступного шлюза в ходе —
    откат набора; вне хода — повторы."""
    with f.p.memory.lock():
        out = Out()
        st = f.slot(slot)
        if not st or str(msg.get("id") or "") != st.get("id"):
            return out                                    # чужая или устаревшая команда
        state = str(msg.get("state") or "")
        if state not in ("accepted", "done", "reverted", "revert_failed") + FAILURES:
            return out
        st["state"] = state
        st["step"] = str(msg.get("step") or st.get("step") or "")[:32]
        text = " ".join(str(msg.get("error") or "").split())[:300]
        st["error"] = why_rec(Reason(why="gateway", detail=text)) if text else ""    # слова шлюза — данными
        st["at"] = now_iso(f)
        st["off_since"] = ""
        f.slot_set(slot, st)
        out.live = True
        run = f.p.hooks.run()
        mine = bool(st.get("run")) and st["run"] == run.get("id")
        if mine and run.get("state") == RUNNING:
            if state == "done":
                run["steps"].append(["gw", int(slot), st["target"]])
                run["undo"] = len(run["steps"])
                f.run_set(run)
            elif state in FAILURES:
                return _rollback.begin(f, run, out, int(slot), Reason(why="gateway", detail=text or state))
        elif mine and run.get("state") == ROLLING_BACK:
            if state in ("reverted", "revert_failed"):
                _rollback.revert_answered(f, run, int(slot), state)
        elif not st.get("run") or state in ("reverted", "revert_failed"):
            # догон или следование вне хода; удержание прошлого хода доведено
            out.merge(_outside.outside_ack(f, slot, st, state))
        return out.merge(tick(f))

