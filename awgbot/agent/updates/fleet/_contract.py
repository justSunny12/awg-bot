"""_contract.py — прежние словари и итог такта набора — типами договора.

Ход и состояние шлюза хранят причины кодом с данными, память процесса — почему
ход стоит, тоже кодом: договор берёт их как есть. Строка в поле причины —
значение прежнего вида (его писал выпуск до кодов, а ход переживает обновление
самого сервера): её код восстанавливает порт слов прежним переводом.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, cast

from awgbot.agent.reserve.model import AfterVersion
from awgbot.agent.updates.fleet._common import Out, Rec, rec_reason
from awgbot.agent.updates.model import (CommandKind, CommandWhy, Expect, FleetCard, FleetGw, FleetOut, FleetPlan,
                                        FleetRun, GwState, GwStep, MessageRef, Reason, ReleaseRef, RunProgress,
                                        RunState, RunStep, Send, ServerAct, UpdBody, Wait)
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.updates.fleet.ops import Fleet

_RUN_STATES = ("running", "rolling_back", "done", "rolled_back", "rollback_failed")
_GW_STATES = ("queued", "sent", "accepted", "done", "failed", "rolled_back", "refused", "lost", "reverting",
              "reverted", "revert_failed")
_WHYS = ("fleet", "catchup", "follow")
_KINDS = ("upd", "upd_commit", "upd_revert")
_ACTS = ("apply", "commit", "revert")


def _moment(value: Any) -> Moment | None:
    return Moment(str(value)) if value else None


def release_ref(rel: Any) -> ReleaseRef:
    return ReleaseRef(tag=str(rel.tag), asset_url=rel.asset_url or None, sha256=rel.sha256 or None,
                      sig_url=getattr(rel, "sig_url", None) or None, generation=int(rel.awg_generation()))


def _body(what: str, body: Rec) -> UpdBody:
    if what == "upd":
        why = str(body.get("why") or "")
        return UpdBody(id=str(body["id"]), target=str(body.get("target") or ""),
                       digest=str(body.get("digest") or ""),
                       why=cast(CommandWhy, why) if why in _WHYS else None,
                       hold=bool(body.get("hold")), tries=int(body.get("tries") or 0))
    if what == "upd_revert":
        return UpdBody(id=str(body["id"]), to=str(body.get("to") or ""))
    return UpdBody(id=str(body["id"]))


def out(o: Out) -> FleetOut:
    sends = [Send(slot=int(slot), what=cast(CommandKind, what), body=_body(what, body))
             for slot, what, body in o.send if what in _KINDS]
    server = cast(ServerAct, o.server) if o.server in _ACTS else ""
    return FleetOut(send=sends, server=server, step=release_ref(o.step) if o.step is not None else None,
                    facts=list(o.facts), live=bool(o.live), final=bool(o.final))


def reason(f: Fleet, value: Any, main: bool) -> Reason | None:
    """Хранимая причина: словарь кода — как есть; строка прежнего вида — переводом
    порта слов (`main` — не удался сервер AWG); пусто — `None`."""
    if isinstance(value, dict):
        return rec_reason(value)
    return f.p.words.legacy(str(value or ""), main)


def step(f: Fleet, st: Rec) -> GwStep | None:
    if not st:
        return None
    state = str(st.get("state") or "")
    why = str(st.get("why") or "")
    return GwStep(run=str(st.get("run") or ""), target=str(st.get("target") or ""), prev=str(st.get("prev") or ""),
                  state=cast(GwState, state) if state in _GW_STATES else "", step=str(st.get("step") or "")[:32],
                  error=reason(f, st.get("error"), False),
                  why=cast(CommandWhy, why) if why in _WHYS else None, hold=bool(st.get("hold")),
                  tries=int(st.get("tries") or 0), next_at=_moment(st.get("next_at")), final=bool(st.get("final")))


def gateway(f: Fleet, row: Rec) -> FleetGw:
    bot = row.get("agent_bot") or {}
    return FleetGw(slot=int(row["slot"]), name=str(row["name"]), label=str(row["label"] or ""),
                   version=str(row["version"] or ""), online=bool(row["online"]), seen=_moment(row.get("seen")),
                   active=bool(row["active"]), device=bool(row["device"]), upd=bool(row["upd"]),
                   release=bool(row["release"]), participant=bool(row["participant"]),
                   bot=str(bot.get("username") or "") if isinstance(bot, dict) else "",
                   want=str(row.get("want") or ""), step=step(f, row.get("upd_state") or {}))


def run(f: Fleet, r: Rec) -> FleetRun | None:
    if not r:
        return None
    state = str(r.get("state") or "")
    failed_on = r.get("failed_on")
    failed_main = failed_on == "main"
    failed = r.get("revert_failed") or []
    mark = r.get("server") or {}
    kind = str(mark.get("kind") or "") if isinstance(mark, dict) else ""
    msg = r.get("msg") or []
    return FleetRun(
        id=str(r.get("id") or ""), tag=str(r.get("tag") or ""), prev=str(r.get("prev") or ""),
        state=cast(RunState, state) if state in _RUN_STATES else "", at=_moment(r.get("at")),
        steps=[RunStep(slot=None if s[0] == "main" else int(s[1]), tag=str(s[-1])) for s in r.get("steps") or []],
        undo=int(r.get("undo") or 0), failed_main=failed_main,
        failed_slot=int(failed_on) if isinstance(failed_on, int) and not isinstance(failed_on, bool) else None,
        reason=reason(f, r.get("reason"), failed_main),
        revert_failed_main="main" in failed, revert_failed=[int(x) for x in failed if x != "main"],
        reason_main=reason(f, r.get("reason_main"), True),
        main_undone=bool(r.get("main_undone")),
        server_step=cast(Literal["apply", "revert"], kind) if kind in ("apply", "revert") else None,
        message=MessageRef(chat=int(msg[0]), message=int(msg[1])) if len(msg) == 2 else None)


def wait_of(rec: Rec) -> Wait | None:
    """Почему ход стоит — из кода памяти процесса (`wait_rec`); пусто — не стоит."""
    why = str((rec or {}).get("why") or "")
    if why in ("releases", "reconnect"):
        return Wait(why=cast(Literal["releases", "reconnect"], why))
    if why == "outside":
        slot = rec.get("slot")
        return Wait(why="outside", slot=int(slot) if isinstance(slot, int) else None,
                    target=str(rec.get("target") or ""))
    return None


def after_version(shift: Rec) -> AfterVersion | None:
    if not shift:
        return None
    return AfterVersion(out=bool(shift.get("out")), inn=bool(shift.get("in")), line=bool(shift.get("line")),
                        back=bool(shift.get("back")), peer=str(shift.get("name") or ""),
                        version=str(shift.get("version") or ""), floor=str(shift.get("floor") or ""),
                        peer_version=str(shift.get("peer_version") or ""),
                        peer_floor=str(shift.get("peer_floor") or ""))


def plan(f: Fleet, d: Rec, *, settled: bool, wait: Rec, expect: Rec, shift: Rec) -> FleetPlan:
    rows = list(d["gateways"])
    until = expect.get("until") if expect else None
    return FleetPlan(release=str(d["release"]), tag=str(d["tag"]), body=str(d["body"] or ""),
                     server=str(d["server"]), server_want=str(d["server_want"] or ""),
                     gw_changes=bool(d["gw_changes"]), needs_gw=bool(d["needs_gw"]),
                     needs_gw_ver=str(d["needs_gw_ver"] or ""), gateways=[gateway(f, g) for g in rows],
                     run=run(f, d["run"]), pair_after=after_version(shift), settled=settled,
                     wait=wait_of(wait),
                     expect=Expect(slots=[int(x) for x in expect["slots"]], until=Moment(str(until)))
                     if until else None)


def progress(d: Rec | None) -> RunProgress | None:
    if not d:
        return None
    return RunProgress(tag=str(d["tag"]), n=int(d["n"]), total=int(d["total"]))


def card(f: Fleet, d: Rec) -> FleetCard | None:
    if not d:
        return None
    return FleetCard(row=gateway(f, d["row"]), release=str(d["release"]), run=run(f, d["run"]))
