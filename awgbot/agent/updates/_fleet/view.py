"""view.py — ход, шлюзы и план набора типами договора (`Run`, `FleetGw`, `Plan`)."""
from __future__ import annotations

import dataclasses
from typing import Any, Literal, cast, get_args

from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import order, plan, server
from awgbot.agent.updates._fleet.common import Rec, rec_reason
from awgbot.agent.updates._fleet.state import gw, run
from awgbot.agent.updates._self import target as tg
from awgbot.agent.updates.github.release import tag_of
from awgbot.agent.updates.model import (CommandWhy, Expect, FleetGw, GwState, GwStep, Plan, RunState, RunStep, Wait,
                                        Run)
from awgbot.proto import release as own_release
from awgbot.proto.types import Moment

_RUN_STATES = get_args(RunState)
_GW_STATES = get_args(GwState)
_WHYS = get_args(CommandWhy)


def _moment(value: Any) -> Moment | None:
    return Moment(str(value)) if value else None


def step(st: Rec) -> GwStep | None:
    if not st:
        return None
    state = str(st.get("state") or "")
    why = str(st.get("why") or "")
    return GwStep(run=str(st.get("run") or ""), target=str(st.get("target") or ""), prev=str(st.get("prev") or ""),
                  state=cast(GwState, state) if state in _GW_STATES else "", step=str(st.get("step") or "")[:32],
                  error=rec_reason(st.get("error")), why=cast(CommandWhy, why) if why in _WHYS else None,
                  hold=bool(st.get("hold")), tries=int(st.get("tries") or 0), next_at=_moment(st.get("next_at")),
                  final=bool(st.get("final")))


def gateway(c: Ctx, row: Rec, want: str) -> FleetGw:
    return FleetGw(slot=int(row["slot"]), version=str(row["version"] or ""), online=bool(row["online"]),
                   active=bool(row["active"]), release=bool(row["release"]),
                   participant=bool(row["participant"]), want=want, step=step(gw(c, int(row["slot"]))))


def gateways(c: Ctx) -> list[FleetGw]:
    want = plan.gw_target(c)
    tag = want.tag if want is not None else ""
    return [gateway(c, g, tag) for g in sorted(plan.gateways(c), key=lambda r: r["slot"])]


def one(c: Ctx, slot: int) -> FleetGw | None:
    row = plan.row(c, slot)                               # один канал, а не каналы всех слотов
    if row is None:
        return None
    want = plan.gw_target(c)
    return gateway(c, row, want.tag if want is not None else "")


def run_of(r: Rec) -> Run | None:
    if not r:
        return None
    state = str(r.get("state") or "")
    failed_on = r.get("failed_on")
    failed = r.get("revert_failed") or []
    mark = r.get("server") or {}
    kind = str(mark.get("kind") or "") if isinstance(mark, dict) else ""
    return Run(id=str(r.get("id") or ""), tag=str(r.get("tag") or ""), prev=str(r.get("prev") or ""),
               state=cast(RunState, state) if state in _RUN_STATES else "", at=_moment(r.get("at")),
               steps=[RunStep(slot=None if s[0] == "main" else int(s[1]), tag=str(s[-1])) for s in r.get("steps") or []],
               undo=int(r.get("undo") or 0), n=0, total=0, failed_main=failed_on == "main",
               failed_slot=int(failed_on) if isinstance(failed_on, int) and not isinstance(failed_on, bool) else None,
               reason=rec_reason(r.get("reason")), revert_failed_main="main" in failed,
               revert_failed=[int(x) for x in failed if x != "main"], reason_main=rec_reason(r.get("reason_main")),
               main_undone=bool(r.get("main_undone")),
               server_step=cast(Literal["apply", "revert"], kind) if kind in ("apply", "revert") else None)


def current(c: Ctx) -> Run | None:
    """Ход со счётом шагов; строки слотов читаются, только если ход идёт."""
    r = run(c)
    got = run_of(r)
    if got is None or got.state not in ("running", "rolling_back"):
        return got
    n, total = plan.progress(c, r, plan.once(c))
    return dataclasses.replace(got, n=n, total=total)


def _wait(rec: Rec | None) -> Wait | None:
    why = str((rec or {}).get("why") or "")
    if why in ("releases", "reconnect"):
        return Wait(why=cast(Literal["releases", "reconnect"], why))
    if why == "outside" and rec is not None:
        slot = rec.get("slot")
        return Wait(why="outside", slot=int(slot) if isinstance(slot, int) else None,
                    target=str(rec.get("target") or ""))
    return None


def plan_of(c: Ctx, target: str = "") -> Plan:
    # потолок — чтение службы хоста при идущем переезде: одно на план и только когда есть из чего выбирать (без
    # списка выпусков цели и причины нет, и план отвечает, даже когда служба хоста молчит)
    top = aim.ceiling(c) if aim.releases(c) else None
    tgt = aim.release_of(c, target) if target else None
    if tgt is None:
        tgt = aim.target(c, top)
    rel = aim.release(c)
    gw_now = plan.gw_target(c, rel)
    gw_want = plan.gw_target(c, tgt.tag) if tgt is not None else None
    mt = plan.main_target(c, tgt)
    r = run(c)
    state = r.get("state")
    settled = server.settled(c)
    # откат ждёт переподключения тех же шлюзов тем же правилом, что ход вперёд (`rollback.backward`); посреди шага
    # сервера ход стоит за ним и шлюзов не ждёт — такт тогда каналов не читает, план повторяет такт
    expect = order.expect_view(c, r, plan.once(c)) if settled and state in ("running", "rolling_back") else None
    wait: Wait | None = None
    if state == "running":
        wait = _wait(c.mem.waits.get(str(r.get("id") or "")))
    elif state == "rolling_back" and expect is not None:
        # память причин пишет только ход вперёд; в откате ход стоит за сервером (это говорит `settled`) или за
        # переподключением — его называют факты, а не прежняя причина хода вперёд
        wait = Wait(why="reconnect")
    return Plan(release=rel, tag=tgt.tag if tgt is not None else "", body=tgt.body if tgt is not None else "",
                server=tag_of(own_release.VERSION), server_want=mt.tag if mt is not None else "",
                gw_changes=gw_want is not None and (gw_now is None or gw_want.tag != gw_now.tag),
                settled=settled, wait=wait,
                expect=Expect(slots=expect[0], until=expect[1]) if expect is not None else None,
                blocked=tg.blocked(c, tgt, top))


__all__ = ["current", "gateways", "one", "plan_of", "run_of", "step"]
