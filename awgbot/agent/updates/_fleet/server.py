"""server.py — шаг сервера AWG над собой в ходе набора: ступень с удержанием прежнего, фиксация, откат набора.

Шаг отмечается в ходе до того, как ушёл установщик (вид, ожидаемая версия, процесс, момент): иначе такт, пришедший,
пока установщик ещё собирает ядро (минуты, сторожа ещё нет), запустил бы второй. Ждём факта: тот же процесс — пока
установка идёт (`update.state().busy`) или идут первые `SPAWN_GRACE_S` после запуска; новый процесс — пока сторож
обновления взведён. Факт — установленная версия: ожидаемая — шаг сделан; другая или `STEP_MAX_S` без конца — шаг
не удался (ступень — откат набора, откат — сервер не вернулся).

Откат сервера не делается, пока сервер занят резервом: откат вернул бы код, а со снимком данных и базу на момент
обновления — гостевой экземпляр снялся бы, пользователи второго сервера остались бы без связи; свои у второго
сервера по возвращённой базе стали бы здешними. Сервер остаётся на новой версии (сервер не вернулся, с причиной),
шлюзы откатываются своим порядком.
"""
from __future__ import annotations

import logging

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import rollback
from awgbot.agent.updates._fleet.common import (ROLLING_BACK, RUNNING, SPAWN_GRACE_S, STEP_MAX_S, Out, Rec, now_iso,
                                                since, why_rec)
from awgbot.agent.updates._fleet.state import busy, run, run_set
from awgbot.agent.updates._self import apply as own
from awgbot.agent.updates._self import cache
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.model import ReleaseRef, Reason
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.updates")


def settled(c: Ctx) -> bool:
    """Сервер не посреди своего шага: сторож не взведён и отметки шага нет."""
    return not c.host.guard_armed() and not run(c).get("server")


def mark(c: Ctx, r: Rec, kind: str, want: str) -> None:
    r["server"] = {"kind": kind, "want": str(want or ""), "proc": c.mem.proc, "at": now_iso(c)}


def wait(c: Ctx, r: Rec, out: Out) -> bool:
    """`True` — сервер посреди шага (ждём факта) или шаг только что признан неудавшимся (`out` несёт откат)."""
    if c.host.guard_armed():
        return True
    got = r.get("server") or {}
    if not got:
        return False
    age = since(c, str(got.get("at") or ""))
    same = got.get("proc") == c.mem.proc
    if age < STEP_MAX_S and (busy(c) or (same and age < SPAWN_GRACE_S)):
        return True
    want = parse_version(str(got.get("want") or ""))
    ok = want is not None and cache.installed() == want
    r.pop("server", None)
    run_set(c, r)
    if ok:
        return False
    if got.get("kind") == "apply":
        steps = r.get("steps") or []
        if steps and steps[-1][0] == "main":
            steps.pop()
        r["undo"] = len(steps)
        why = Reason(why="server_step_late") if age >= STEP_MAX_S else Reason(why="server_step_not_applied")
        out.merge(rollback.begin(c, r, Out(), "main", why))
    else:
        out.merge(_revert_failed_run(c, r, Reason(why="server_not_back")))
    return True


def held(c: Ctx) -> Reason | None:
    """Сервер занят резервом — причина кодом; `None` — свободен."""
    h = c.hold.get().held()
    if h is None:
        return None
    if h.why == "away" or (h.why == "reserve_busy" and h.busy in ("leaving", "returning")):
        return Reason(why="server_held_away", peer=h.peer)
    if h.why == "reserve_hosting" or (h.why == "reserve_busy" and h.busy in ("taking", "releasing")):
        return Reason(why="server_held_guest", peer=h.peer)
    return None


def act(c: Ctx, out: Out) -> Out:
    """Исполнить `out.server` (после того, как слово хода показало шаг). Отказ — следующий такт."""
    if out.server == "apply":
        hold_id = str(run(c).get("id") or "") or "1"
        rel: Release = out.step
        step = ReleaseRef(tag=rel.tag, asset_url=rel.asset_url, sha256=rel.sha256, sig_url=rel.sig_url,
                          generation=rel.awg_generation())
        try:
            own.apply(c, step, hold_id)
        except (ApiError, HostRefused) as e:
            log.warning("набор: ступень сервера %s не запустилась: %s", step.tag, e)
            code, data = _refusal(e)
            return failed(c, Reason(why="server_apply_failed", code=code[:32]), data)
        return Out()
    if out.server == "commit":
        try:
            c.host.commit()
        except HostRefused as e:
            log.warning("набор: фиксация сервера не запущена: %s", e)
        return Out()
    if out.server == "revert":
        why = held(c)
        if why is not None:
            return revert_failed(c, why)
        try:
            ready = c.host.revert_ready()
        except HostRefused:
            ready = False                       # не узнать — откат на месте без уверенности не начинают
        if not ready:
            return revert_failed(c, Reason(why="server_no_prev"))
        try:
            c.host.revert()
        except HostRefused as e:
            log.warning("набор: откат сервера не запущен: %s", e)
    return Out()


def _refusal(e: Exception) -> tuple[str, Rec]:
    if isinstance(e, HostRefused):
        r = e.refusal
        return r.code, {"op": r.op, "why": r.why} if r.why else {"op": r.op}
    assert isinstance(e, ApiError)
    data = dict(e.data or {})
    if e.name == "failed":
        return str(data.pop("why", "") or "failed"), data
    return e.name, data


def failed(c: Ctx, reason: Reason, data: Rec | None = None) -> Out:
    """Ступень сервера не запустилась — сервер на прежнем: шаг снимается, откат того, что успели (пауза пары,
    попрошенная под ступень, снята самой ступенью)."""
    with c.mem.lock:
        r = run(c)
        if r.get("state") != RUNNING:
            return Out()
        r.pop("server", None)
        steps = r.get("steps") or []
        if steps and steps[-1][0] == "main":
            steps.pop()
        r["undo"] = len(steps)
        return rollback.begin(c, r, Out(), "main", reason, data)


def revert_failed(c: Ctx, reason: Reason) -> Out:
    """Откатить сервер нечем или нельзя — остальные откатываются дальше."""
    with c.mem.lock:
        r = run(c)
        if r.get("state") != ROLLING_BACK:
            return Out()
        r.pop("server", None)
        return _revert_failed_run(c, r, reason)


def _revert_failed_run(c: Ctx, r: Rec, reason: Reason) -> Out:
    if "main" not in r.setdefault("revert_failed", []):
        r["revert_failed"].append("main")
    r["reason_main"] = why_rec(reason)
    run_set(c, r)
    return rollback.backward(c, r, Out(live=True))


__all__ = ["act", "failed", "held", "mark", "revert_failed", "settled", "wait"]
