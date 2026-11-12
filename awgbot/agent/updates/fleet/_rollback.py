"""_rollback.py — откат набора, «🔁 Повторить» и откат сервера сторожем на старте.

Откат — шагами хода в обратном порядке, по одному: шлюз — `upd_revert`
(прежнее у него в удержании, без сети), сервер — `awg-bot __update_revert` и
перезапуск, откат продолжает новый (прежний) процесс. Каждое состояние отката
уже встречалось в ходе вперёд. Хост, не вернувшийся, — в `revert_failed`,
остальные откатываются дальше; итог — `rollback_failed`, и автоматических
команд шлюзам нет до «🔁 Повторить».

Удержание сервера — одно на ход и держит самое первое прежнее (awg-bot.sh),
а ступени сервера могут перемежаться шагами шлюзов (`needs_gw` следующей
ступени). Поэтому сервер откатывается один раз — на первом же его шаге с
конца, сразу на версию до хода (`main_prev`); прочие его шаги откат
пропускает, шлюзы между ними откатываются своим порядком. Сервер старше
агентов на время отката — тот же случай, что понижение при восстановлении
(канал совместим в обе стороны).

Откат сервера сторожем: метку пишет `awg-bot.sh`, прежний процесс на старте
разбирает по ней ход один раз (в метку дописываются `taken` и версия) и отдаёт
факт; метка уходит, только когда о факте сказано, — не сказано (Telegram
недоступен — частая причина самого отката) — факт повторяет следующий старт
или такт набора, без второго разбора хода. Причины пишутся в ход кодом с данными
(`why_rec`); строка журнала об откате — словами порта слов, теми же, что покажет
живое сообщение.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from awgbot.agent.updates.fleet import _order, _plan
from awgbot.agent.updates.fleet._common import (ACTIVE_RUN, GW_STEP_MAX_S, LOST_AFTER_S, ROLLBACK_FAILED, ROLLED_BACK,
                                                ROLLING_BACK, RUNNING, Out, Rec, now_iso, since, why_rec)
from awgbot.agent.updates.model import FleetFact, Reason

if TYPE_CHECKING:
    from awgbot.agent.updates.fleet.ops import Fleet

# имя журнала — прежнее: по нему строки набора узнают в журнале службы
log = logging.getLogger("awgbot.fleet")

REVERT_NO_ANSWER = Reason(why="gw_revert_no_answer")


# ── откат хода ───────────────────────────────────────────────────────────────

def begin(f: Fleet, run: Rec, out: Out, failed_on: int | str, reason: Reason, data: Rec | None = None) -> Out:
    """Откат хода: на ком не удался (`failed_on`) и почему — кодом (`data` — данные
    отказа применения у ступени сервера)."""
    run["state"] = ROLLING_BACK
    run["failed_on"] = failed_on
    run["reason"] = why_rec(reason, data)
    f.run_set(run)
    out.live = True
    log.info("набор: ход до %s — откат (%s: %s)", run.get("tag"), failed_on, f.p.words.stored(run["reason"]))
    return backward(f, run, out)


def backward(f: Fleet, run: Rec, out: Out) -> Out:
    if f.p.hooks.server_wait(run, out):
        return out                                        # откат сервера ещё идёт — ждём факта
    steps = run.get("steps") or []
    gws = _plan.gateways(f)
    online = {g["slot"]: g for g in gws}
    if _order.expecting(f, run, gws):
        return out                                        # шлюзы прежнего процесса ещё переподключаются
    while int(run.get("undo") or 0) > 0:
        undo = int(run["undo"])
        step = steps[undo - 1]
        if step[0] == "gw":
            slot = int(step[1])
            st = f.slot(slot)
            g = online.get(slot)
            if st.get("state") == "reverting":
                if g is not None and g["online"] and st.get("pending") == "upd_revert":
                    # команда не ушла (сессия упала на отправке) — снова новой сессией
                    out.send.append((slot, "upd_revert", {"id": st["id"], "to": st.get("prev") or run.get("prev")}))
                    return out
                if g is not None and g["online"] and since(f, str(st.get("at") or "")) >= GW_STEP_MAX_S:
                    # на связи, а ответа на откат нет (команда не о его установке —
                    # устройство слота сменили посреди хода, агент её не знает)
                    st["state"], st["error"] = "revert_failed", why_rec(REVERT_NO_ANSWER)
                    f.slot_set(slot, st)
                    revert_answered(f, run, slot, "revert_failed")
                    continue
                if g is not None and (g["online"] or since(f, str(st.get("at") or "")) < LOST_AFTER_S):
                    return out                            # ждём его ответа (или переподключения — не дольше 15 минут)
                st["state"] = "done"                      # пропал посреди отката: вернувшись, получит upd_revert
                f.slot_set(slot, st)
                run["undo"] = undo - 1
                continue
            if g is None or not g["online"] or not st.get("hold"):
                run["undo"] = undo - 1                    # недоступный: доведётся по hello (вне хода)
                continue
            st["state"], st["pending"] = "reverting", "upd_revert"
            st["at"] = now_iso(f)
            f.slot_set(slot, st)
            f.run_set(run)
            out.send.append((slot, "upd_revert", {"id": st["id"], "to": st.get("prev") or run.get("prev")}))
            out.live = True
            return out
        # сервер — один откат на ход, сразу на версию до хода (прежнее в
        # удержании — самое первое); прочие его шаги уже откачены этим
        run["undo"] = undo - 1
        if run.get("main_undone"):
            continue
        run["main_undone"] = True
        _order.expect(f, run, gws)
        f.p.hooks.server_mark(run, "revert", str(run.get("main_prev") or ""))
        f.run_set(run)
        out.server, out.live = "revert", True
        return out
    run["state"] = ROLLBACK_FAILED if run.get("revert_failed") else ROLLED_BACK
    run["at"] = now_iso(f)
    f.run_set(run)
    out.live = out.final = True
    log.info("набор: откат хода до %s — %s", run.get("tag"), run["state"])
    return out


def revert_answered(f: Fleet, run: Rec, slot: int, state: str) -> None:
    steps = run.get("steps") or []
    undo = int(run.get("undo") or 0)
    if undo and steps[undo - 1][0] == "gw" and int(steps[undo - 1][1]) == slot:
        run["undo"] = undo - 1
    st = f.slot(slot)
    st["hold"] = False
    f.slot_set(slot, st)
    if state == "revert_failed" and slot not in run.setdefault("revert_failed", []):
        run["revert_failed"].append(slot)
    f.run_set(run)


# ── «🔁 Повторить» ───────────────────────────────────────────────────────────

def gw_retry(f: Fleet, slot: int) -> str:
    """«🔁 Повторить» на уведомлении о неудачном догоне одного шлюза: не
    ждать расписания повтора — команда уйдёт ближайшим тактом. Пусто —
    сброшено; «running» — идёт ход; «nothing» — повторять нечего; «fenced» —
    сервер лишён кворума (решений не исполняет, кнопка за загородкой бота)."""
    if f.p.reserve.barred():
        return "fenced"
    with f.p.memory.lock():
        if f.p.hooks.run().get("state") in ACTIVE_RUN:
            return "running"
        st = f.slot(slot)
        if st.get("run") or st.get("state") not in ("failed", "rolled_back", "refused"):
            return "nothing"
        st["tries"], st["next_at"], st["final"] = 0, "", False
        f.slot_set(slot, st)
        return ""


def retry(f: Fleet) -> str:
    """Набор откатился или откат не прошёл — ход заново с того, что стоит;
    догоны, не прошедшие трижды, — заново. Пусто — начато; иначе причина."""
    with f.p.memory.lock():
        for gw in f.p.slots.rows():
            st = f.slot(gw.id)
            if not st.get("run") and st.get("state") in ("failed", "rolled_back", "refused"):
                st["tries"], st["next_at"], st["final"] = 0, "", False
                f.slot_set(gw.id, st)
        run = f.p.hooks.run()
        if run.get("state") not in (ROLLED_BACK, ROLLBACK_FAILED):
            return ""
        target = _plan.target(f)
        if target is None:
            return "nothing"
        if run.get("state") == ROLLED_BACK and str(target.tag).lstrip("v") != str(run.get("tag") or "").lstrip("v"):
            return "changed"                              # повтор пошёл бы на другую цель — пусть её и выберут
        if _order.links_busy(f):
            return "links"                                # итог и «🔁 Повторить» остаются на экране до конца смены ключей
        run["state"] = ""                                 # ход закрыт — новый с того, что стоит
        f.run_set(run)
        return f.p.hooks.start(target.tag)


# ── старт процесса: откат сервера сторожем ───────────────────────────────────

def rolled(f: Fleet) -> Out:
    """Сторож вернул прежнюю версию сервера (метка awg-bot.sh): факт; в ходе —
    снимается только последний шаг сервера (сторож вернул одну ступень),
    остальное откатывается обратным ходом. Ход разбирается один раз (метка
    помечается `taken`); факт несёт момент метки — метка уходит, когда о нём
    сказано (`told`)."""
    with f.p.memory.lock():
        out = Out()
        mark = f.p.marks.rolled_mark()
        if not mark:
            return out
        ver, prev = str(mark.get("version") or ""), str(mark.get("prev") or f.p.setup.installed())
        minutes = f.p.marks.rolled_minutes(mark)          # окно, по которому решал установщик; нет — своё
        if mark.get("taken"):
            tag = str(mark.get("tag") or "")
        else:
            run = f.p.hooks.run()
            tag = (run.get("tag") if run.get("state") == RUNNING else ver) or ver
            if not f.p.marks.rolled_mark_take(mark, tag):
                f.p.marks.drop_rolled_mark(str(mark.get("at") or ""))   # как прежде: сказать — одна попытка
            if run.get("state") == RUNNING:
                steps = run.get("steps") or []
                if steps and steps[-1][0] == "main":
                    steps.pop()                           # ступень, которую вернул сторож; прежние — в удержании
                run.pop("server", None)
                run["undo"] = len(steps)
                silent = Reason(why="server_silent", minutes=minutes)
                out.merge(begin(f, run, Out(), "main", silent))
        at = str(mark.get("at") or "")
        out.facts.insert(0, FleetFact(kind="server_rolled_back", version=tag or ver, prev=prev, minutes=minutes,
                                      mark=at))
        return out


def rolled_pending(f: Fleet) -> bool:
    """Об откате сторожем ещё не сказано (такт набора повторит факт)."""
    return f.p.marks.rolled_pending()


def told(f: Fleet, at: str) -> None:
    """Об откате сторожем сказано — метку прочь, только ту же (`at`)."""
    f.p.marks.drop_rolled_mark(at)
