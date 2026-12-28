"""rollback.py — откат набора, «🔁 Повторить» и откат сервера сторожем.

Откат — шагами хода в обратном порядке, по одному: шлюз — `upd_revert` (прежнее у него в удержании, без сети), сервер —
откат службой хоста и перезапуск, откат продолжает новый (прежний) процесс. Сервер не вернулся — откат кончается на нём
(`server._revert_failed_run`): шлюзы остаются с ним на выпуске хода. Шлюз, не вернувшийся, — в `revert_failed` (прежнее у
него осталось — `kept`: снимет фиксация хода, который дойдёт до его версии), остальные откатываются дальше;
кто остался, решает один раз вердикт — шлюз, вернувшийся поздним ответом до итога, и снятый слот не остались; остался
хоть кто-то — итог `rollback_failed`, и автоматических команд шлюзам нет до «🔁 Повторить» (приветствие повторяет лишь
возврат, по которому ждёт ответа). Удержание сервера одно на ход и держит самое первое прежнее: сервер
откатывается один раз — на первом же его шаге с конца, сразу на версию до хода. Откат шлюза, сданный в сессию и не
дошедший, повторяет его приветствие тем же номером (`hello.hello`), такт повторяет только несданный; свободы своей
службы хоста шлюз ждёт сам, и его «занят» — уже итог, как любая неудача; сдача отката снимает отметку `resent` — повтор
новой сдачи даёт свой срок.

Решение об откате (слово шлюза, шаг старта, такт) только записывается: отметку шага и действие ставит и исполняет
один такт набора (`backward`). Иначе отметка шага сервера, поставленная вне такта, без вызова пережила бы
перезапуск и судилась бы как «сервер не вернулся».

Откат сервера сторожем: метку пишет установщик, процесс на старте и такт разбирают по ней ход один раз (в метку
дописываются `taken`, версия и номер хода `run`). В ходе о нём говорит итог хода — с той же причиной и строкой о потере, —
и метка уходит вслед за итогом (`told`). Итога нет (хода не стало, перезапуск между записью итога и его словом, откат
стоит дольше всех своих сроков) — и вне хода говорит событие; метка тогда уходит, когда о нём сказано (действие «после
доставки» `updates.rolled_told`), — не сказано (недоступный Telegram и есть частая причина такого отката) — повторяет
такт, без второго разбора хода (одна метка — одно событие: ключ `dedup` каталога).
"""
from __future__ import annotations

import logging
from typing import Any

from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import plan
from awgbot.agent.updates._fleet.common import (BACK_GRACE_S, GW_STEP_MAX_S, IN_FLIGHT, LOST_AFTER_S, REVERT_NO_ANSWER,
                                                Emit, Out, Rec, now_iso, rec_reason, silent, since, started, unhold, why_rec)
from awgbot.agent.updates._fleet.state import gw, gw_set, run, run_set
from awgbot.agent.updates.github.release import plain
from awgbot.agent.updates.model import Reason
from awgbot.agent.updates.store import ACTIVE_RUN, ROLLBACK_FAILED, ROLLED_BACK, ROLLING_BACK, RUNNING
from awgbot.proto import events as ev
from awgbot.proto import release as own_release

log = logging.getLogger("awgbot.agent.updates")


def _begun(c: Ctx, r: Rec, reason: Reason) -> bool:
    """Встал ли кто-то на выпуск хода или начал вставать. Отказ до установки (архив не скачался, проверка не прошла,
    служба хоста занята) ничего на хосте не менял."""
    if r.get("steps") or reason.why in ("gw_no_answer", "server_silent", "server_step_late", "server_step_not_applied"):
        return True
    mine = (gw(c, slot) for slot in c.store.gw_slots())
    return any(st.get("run") == r.get("id") and st.get("state") in IN_FLIGHT + ("rolled_back",) for st in mine)


def begin(c: Ctx, r: Rec, out: Out, failed_on: int | str, reason: Reason, data: Rec | None = None) -> Out:
    """Ход — в откат; шаги отката ведёт такт набора."""
    r["state"] = ROLLING_BACK
    r["failed_on"] = failed_on
    r["reason"] = why_rec(reason, data)
    r["restored"] = _begun(c, r, reason)
    r.pop("busy_at", None)                                # ожидание свободы перед ступенью кончилось откатом
    run_set(c, r)
    out.live = True
    log.info("набор: ход до %s — откат (%s: %s)", r.get("tag"), failed_on, reason.why)
    return out


def backward(c: Ctx, r: Rec, out: Out, each: plan.Rows) -> Out:
    """Шаги отката по одному; строки слотов — сборщика такта (откат после отказа ступени — тем же тактом)."""
    from awgbot.agent.updates._fleet import order, server
    if server.wait(c, r, out):
        return out                                        # откат сервера ещё идёт — ждём факта
    steps = r.get("steps") or []
    rows = each()
    by_slot = {g["slot"]: g for g in rows}
    if order.expecting(c, r, rows):
        return out                                        # шлюзы прежнего процесса ещё переподключаются
    while int(r.get("undo") or 0) > 0:
        undo = int(r["undo"])
        step = steps[undo - 1]
        if step[0] == "gw":
            slot = int(step[1])
            st = gw(c, slot)
            g = by_slot.get(slot)
            if st.get("state") == "reverting":
                if g is not None and g["online"] and st.get("pending") == "upd_revert":
                    out.send.append((slot, "upd_revert", {"id": st["id"], "to": st.get("prev") or r.get("prev")}))
                    return out
                if g is not None and g["online"] and silent(c, st, g):
                    st["state"], st["error"] = "revert_failed", why_rec(REVERT_NO_ANSWER)
                    gw_set(c, slot, st)
                    revert_answered(c, r, slot, "revert_failed")
                    continue
                if g is not None and (g["online"] or since(c, str(st.get("at") or "")) < LOST_AFTER_S):
                    return out                            # ждём его ответа (или переподключения — не дольше 15 минут)
                st["state"] = "done"                      # пропал посреди отката: вернувшись, получит upd_revert
                gw_set(c, slot, st)
                r["undo"] = undo - 1
                continue
            if g is None or not g["online"] or not st.get("hold"):
                r["undo"] = undo - 1                      # недоступный: доведётся по приветствию (вне хода)
                continue
            st["state"], st["pending"], st["at"] = "reverting", "upd_revert", now_iso(c)
            st.pop("resent", None)                        # новая сдача — новое слово: её повтор даст свой срок
            gw_set(c, slot, st)
            run_set(c, r)
            out.send.append((slot, "upd_revert", {"id": st["id"], "to": st.get("prev") or r.get("prev")}))
            out.live = True
            return out
        r["undo"] = undo - 1
        if r.get("main_undone"):
            continue
        r["main_undone"] = True
        first = not r.get("revert_at")
        if first:
            r["revert_at"] = now_iso(c)               # срок повторов запуска — от первой попытки
        order.expect(c, r, rows)
        server.mark(c, r, "revert", str(r.get("prev") or ""))
        run_set(c, r)
        out.server = "revert"
        out.live = out.live or first                  # повтор шага слово хода не меняет
        return out
    # кто остался, решается здесь один раз: шлюз, успевший до итога ответить «вернулся», и снятый слот — не остались
    r["revert_failed"] = [x for x in r.get("revert_failed") or [] if stayed(c, r, int(x)) is not None]
    r["state"] = ROLLBACK_FAILED if r["revert_failed"] else ROLLED_BACK
    r["at"] = now_iso(c)
    run_set(c, r)
    out.live = out.final = True
    if r["revert_failed"]:
        log.warning("набор: откат хода до %s не удался — остались: %s", r.get("tag"),
                    ", ".join(_named(c, r, int(x)) for x in r["revert_failed"]))
    log.info("набор: откат хода до %s — %s", r.get("tag"), r["state"])
    return out


def stayed(c: Ctx, r: Rec, slot: int) -> Rec | None:
    """Запись шлюза, не вернувшегося в откате хода `r`: в ней его собственная причина (`error`). Вернулся поздним
    ответом, ведёт уже другую команду или слот снят — `None`."""
    st = gw(c, slot)
    return st if st.get("run") == r.get("id") and st.get("state") == "revert_failed" else None


def absent(c: Ctx, r: Rec, rows: list[Rec]) -> list[int]:
    """Слоты шлюзов, которых откат хода `r` не застал: обновились этим ходом, держат прежнее и не на связи. После
    отменённого хода такой шлюз получает откат, как только выйдет на связь участником (`outside`), поэтому слот здесь —
    пригодный и на опознанном выпуске. После неудавшегося отката команд нет до «🔁 Повторить»: пропустивший свой шаг
    остаётся на новой версии, даже если к итогу вернулся на связь, — он тоже здесь. Не вернулся сам сервер —
    откат до шлюзов не дошёл, и пропустивших его нет. Пропавший посреди шага не входит: успел ли он обновиться, сервер не
    знает."""
    out: list[int] = []
    if "main" in (r.get("revert_failed") or []):
        return out
    for g in rows:
        st = gw(c, int(g["slot"]))
        if (not g["online"] or r.get("state") == ROLLBACK_FAILED) and g["usable"] and g["release"] \
                and st.get("run") == r.get("id") and st.get("state") == "done" and st.get("hold"):
            out.append(int(g["slot"]))
    return out


def _named(c: Ctx, r: Rec, slot: int) -> str:
    """Оставшийся и код его причины — строке журнала."""
    why = rec_reason((stayed(c, r, slot) or {}).get("error"))
    code = "?" if why is None else why.why + (f":{why.code}" if why.code else "")
    return f"слот {slot} ({code})"


def revert_answered(c: Ctx, r: Rec, slot: int, state: str) -> None:
    steps = r.get("steps") or []
    undo = int(r.get("undo") or 0)
    if undo and steps[undo - 1][0] == "gw" and int(steps[undo - 1][1]) == slot:
        r["undo"] = undo - 1
    st = gw(c, slot)
    unhold(st, back=state == "reverted")
    gw_set(c, slot, st)
    if state == "revert_failed" and slot not in r.setdefault("revert_failed", []):
        r["revert_failed"].append(slot)
    run_set(c, r)


def _not_followed(st: Rec) -> bool:
    """Шлюз не вернулся вслед за сервером: запись вне хода с итогом «не вернулся»."""
    return st.get("why") == "back" and st.get("state") == "revert_failed" and not st.get("run")


def _again(c: Ctx, slot: int) -> bool:
    """Итог «не вернулся вслед за сервером» снят: возврат снова ведёт такт. Нечего снимать — `False`."""
    st = gw(c, slot)
    if not _not_followed(st):
        return False
    st.update(state="", tries=0, next_at="")
    gw_set(c, slot, st)
    return True


def gw_retry(c: Ctx, slot: int) -> str:
    """Шлюз, не вернувшийся вслед за сервером, — возврат снова ближайшим тактом (запись без итога он возьмёт, если шлюз
    всё ещё новее выпуска набора). Пусто — сброшено; «running» — идёт ход; «nothing» — нечего."""
    with c.mem.lock:
        if run(c).get("state") in ACTIVE_RUN:
            return "running"
        return "" if _again(c, slot) else "nothing"


def retry_reset(c: Ctx) -> Rec:
    """Шлюзы, не вернувшиеся вслед за сервером, — заново; ответ — ход."""
    for slot in c.store.gw_slots():
        _again(c, slot)
    return run(c)


def _run_tells(c: Ctx, mark: dict[str, Any]) -> bool:
    """Скажет ли об откате сторожем итог хода, который им прерван: этот ход ещё откатывается. Каждый шаг отката и ожидание
    переподключения перед ним конечны: стоит дольше всех сроков вместе — такт хода не ведёт, итога ждать нечего. Срок — не
    раньше запуска процесса: выключенный хост ход не вёл."""
    r = run(c)
    if not mark.get("run") or r.get("id") != mark["run"] or r.get("state") != ROLLING_BACK:
        return False
    waited = min(since(c, str(mark.get("at") or "")), since(c, c.clock.moment(started(c))))
    return waited < (GW_STEP_MAX_S + BACK_GRACE_S) * (1 + len(r.get("steps") or []))


def told(c: Ctx) -> None:
    """Итог хода сказан: метка отката сторожем, прервавшего этот ход, — прочь, отдельного события о ней не будет."""
    mark = c.host.rolled()
    if mark.get("run") and mark["run"] == run(c).get("id"):
        c.host.rolled_drop(str(mark.get("at") or ""))


def rolled(c: Ctx) -> Out:
    """Сторож вернул прежнюю версию сервера: в ходе — снимается только последний шаг сервера (сторож вернул одну ступень),
    ход переходит в откат, остальное откатывает такт, а говорит итог хода; вне хода и когда итога не дождаться — событие.
    Ход разбирается один раз (`taken`)."""
    with c.mem.lock:
        out = Out()
        mark = c.host.rolled()
        if not mark:
            return out
        from awgbot.agent.updates._fleet import server
        from awgbot.agent.updates._self.apply import guard_minutes, rolled_of
        ver = str(mark.get("version") or "")
        minutes = guard_minutes(c, mark)
        if mark.get("taken"):
            tag = str(mark.get("tag") or "") or ver
        else:
            r = run(c)
            mine = r.get("state") == RUNNING
            tag = (str(r.get("tag") or "") if mine else ver) or ver
            seen = {**mark, "taken": True, "tag": tag, **({"run": str(r.get("id") or "")} if mine else {})}
            if c.host.rolled_put(seen):
                mark = seen
            else:
                c.host.rolled_drop(str(mark.get("at") or ""))    # сказать — одна попытка: второй разбор хуже
            if mine:
                server.drop_step(r)
                r.pop("server", None)
                out.merge(begin(c, r, Out(), "main", Reason(why="server_silent", minutes=minutes)))
        got = rolled_of(c, mark)
        if got.at is None:
            c.host.rolled_drop(str(mark.get("at") or ""))        # метку без момента сказать нечем
            return out
        if _run_tells(c, mark):
            return out
        out.emits.insert(0, Emit(ev.evt_softwareUpdate_rolled_back, "",
                                 {"version": plain(tag or ver), "prev": got.prev or plain(own_release.VERSION),
                                  "window": minutes * 60, "mark": got.at}))
        return out


__all__ = ["absent", "backward", "begin", "gw_retry", "retry_reset", "revert_answered", "rolled", "stayed", "told"]
