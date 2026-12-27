"""hosts.py — что происходит с каждым хостом парка: шлюз и сервер AWG по фактам хода. Одно и то же видят экран
«⬆️ Обновления» и живое сообщение хода; слова — `render/hosts.py`.

Запись шлюза в наборе (`FleetGw.step`) переживает ход: чужая ходу — это команда вне его (догон, следование, возврат вслед
за сервером) или итог прежнего. Поэтому о ходе судит только запись с его номером. Хода нет или он кончился (`run` —
`None`) — говорит запись вне хода, а без неё отстаёт ли шлюз от выпуска `want`.

Пусто (`""`) — сказать нечего: шлюз на своём месте, а его версия видна и так, либо ходу он не участник и на связи.
"""
from __future__ import annotations

from collections.abc import Container, Iterable
from dataclasses import dataclass
from typing import Final, Literal

from awgbot.agent.updates.model import FleetGw, GwStep, Plan, Reason, Run
from awgbot.common import version as versions
from awgbot.proto.types import Moment

# done — на выпуске хода; updating — обновляется; queue — ждёт очереди; away — не на связи, ход его ждёт; offline — не на связи, обновится позже; stayed — не на связи, ход отменён: на прежней;
# absent — откат его не застал: обновиться успел и ещё на новой; lost_back — пропал посреди обновления, а ход отменён; reverting, reverted — откат; failed — не
# обновился и вернул прежнюю; rfailed — не вернулся; retry — не обновился вне хода, повтор назначен (`next_at`); given_up —
# то же, повторов больше нет; old — ход его не тронул, на прежней
GwState = Literal["", "done", "updating", "queue", "lost_back", "away", "offline", "stayed", "absent", "reverting", "reverted",
                  "failed", "rfailed", "retry", "given_up", "old"]
# next, last, turn — сервер ещё на новой версии и вернётся следующим, последним, в свою очередь; wait — ход стоит
# (`Plan.wait`); failed — новая версия стояла, и её вернули; kept — не вставала: сервер прежней не покидал
ServerState = Literal["done", "updating", "wait", "queue", "reverting", "reverted", "next", "last", "turn", "failed",
                      "kept", "rfailed", "old"]

_FAILED: Final = frozenset({"failed", "rolled_back", "refused"})
_GOING: Final = frozenset({"sent", "accepted"})
_UNDOING: Final = frozenset({"rolling_back", "rolled_back", "rollback_failed"})


@dataclass(frozen=True)
class Gw:
    """`tag` — к чему шлюз идёт или на чём он, `prev` — куда возвращается или вернулся; `reason` — почему не вышло."""
    state: GwState
    tag: str = ""
    prev: str = ""
    reason: Reason | None = None
    next_at: Moment | None = None


@dataclass(frozen=True)
class Server:
    state: ServerState
    reason: Reason | None = None


def behind(version: str, want: str) -> bool:
    """Версия ниже `want`; любая из них не разобрана — не ниже: о том, чего не знаем, «отстаёт» не говорим."""
    a, b = versions.parse(version), versions.parse(want)
    return a is not None and b is not None and a < b


def same(a: str, b: str) -> bool:
    """Один выпуск: «5.0.1» и «v5.0.1»."""
    got = versions.parse(a)
    return got is not None and got == versions.parse(b)


def active(run: Run | None) -> Run | None:
    """Ход, если он идёт, — вперёд или откатом."""
    return run if run is not None and run.state in ("running", "rolling_back") else None


def gateway(g: FleetGw, run: Run | None, want: str) -> Gw:
    """Шлюз `g` в ходе `run` (`None` — вне хода); `want` — выпуск, к которому ведётся парк."""
    if run is None:
        return _outside(g, want)
    st = g.step if g.step is not None and g.step.run == run.id else None
    if run.state == "running" and not g.online and (st is None or st.state not in _GOING):
        return Gw("away", run.tag, g.version)             # и сделавший шаг: без любого шлюза ход дальше не идёт
    mine = _step(g, st, run) if st is not None else None
    return mine if mine is not None else _untouched(g, run)


def _step(g: FleetGw, st: GwStep, run: Run) -> Gw | None:
    """По записи этого хода; она ничего не решает (ещё не послана) — `None`."""
    prev = str(st.prev or run.prev)
    tag = str(st.target or run.tag)
    if st.state in _FAILED:
        return Gw("failed", tag, prev, st.error)
    if st.state == "revert_failed":
        return Gw("rfailed", tag, prev, st.error)
    if st.state == "reverting":
        return Gw("reverting", tag, prev)
    if st.state == "reverted":
        return Gw("reverted", tag, prev)
    if st.state == "done":
        # после неудавшегося отката команд нет: пропустивший свой шаг остаётся на новой, даже вернувшись на связь
        # (не вернулся сервер — шлюзы остались с ним, и пропустивших откат нет)
        missed = not run.revert_failed_main and (run.state == "rollback_failed" and st.hold
                                                 or run.state in _UNDOING and not g.online)
        return Gw("absent" if missed else "done", tag, prev)
    if st.state in _GOING:
        return Gw("lost_back" if run.state in _UNDOING and not g.online else "updating", tag, prev)
    return None


def _untouched(g: FleetGw, run: Run) -> Gw:
    """Ход шлюза не касался: ещё не дошёл, не дойдёт или нечего менять."""
    late = behind(g.version, run.tag)
    if not g.online:
        if not late:
            return Gw("old" if g.version else "", g.version)
        return Gw("offline" if run.state == "done" else "stayed", run.tag, g.version)
    if not g.participant:
        return Gw("")
    if late and run.state == "running":
        return Gw("queue", run.tag, g.version)
    return Gw("old" if g.version else "", g.version)


def _outside(g: FleetGw, want: str) -> Gw:
    """Вне хода: команда догона, следования или возврата, а без неё — отстал и не на связи."""
    st = g.step
    if st is not None and st.state == "revert_failed":
        if st.why == "back":
            return Gw("rfailed", st.prev, st.target, st.error)
        if same(g.version, st.target):                    # с тех пор его могли обновить руками
            return Gw("rfailed", st.target, st.prev, st.error)
    if st is not None and not st.run:
        if st.state in _GOING:
            return Gw("updating", st.target, st.prev)
        if st.state == "reverting":
            return Gw("reverting", *((st.prev, st.target) if st.why == "back" else (st.target, st.prev)))
        if st.state in _FAILED and behind(g.version, st.target):
            if st.final:
                return Gw("given_up", st.target, st.prev, st.error)
            if st.next_at is not None:
                return Gw("retry", st.target, st.prev, st.error, st.next_at)
    if not g.online and behind(g.version, want):
        return Gw("offline", want, g.version)
    return Gw("")


def server(run: Run, plan: Plan) -> Server:
    """Сервер AWG в ходе `run`. Свой шаг сервера один, но ступеней в нём бывает несколько (обязательные выпуски по пути):
    обновлён он, когда стоит на выпуске последней ступени и та закончена (`Plan.settled`)."""
    steps = [s for s in run.steps if s.slot is None]
    if run.state in ("running", "done"):
        if run.server_step == "apply" or steps and (not same(steps[-1].tag, plan.server) or not plan.settled):
            return Server("updating")
        if not behind(plan.server, run.tag):
            return Server("done")
        if steps:                                         # промежуточный выпуск стоит, следующая ступень — ближайшим тактом
            return Server("updating")
        if run.state == "done":
            return Server("old")
        return Server("wait" if plan.wait is not None else "queue")
    if run.server_step == "revert":
        return Server("reverting")
    if run.state == "rolling_back" and steps and not run.main_undone:
        return Server(_turn(run))
    if run.revert_failed_main:
        return Server("rfailed", run.reason_main)
    if run.failed_main:
        return Server("failed" if _guarded(run) or steps else "kept", run.reason)
    return Server("reverted" if steps else "old")


def _turn(run: Run) -> ServerState:
    """Когда вернётся сервер: откат идёт с конца шагов, а сервер возвращается весь на последней своей ступени."""
    left = run.steps[:int(run.undo)]
    mine = [i for i, s in enumerate(left) if s.slot is None]
    if not mine:
        return "old"
    if all(s.slot is None for s in left[mine[-1]:]):
        return "next"
    return "turn" if any(s.slot is not None for s in left[:mine[-1]]) else "last"


def _guarded(run: Run) -> bool:
    """Новую версию сервера вернул сторож: шага сервера в ходе уже нет, а версия менялась."""
    return run.failed_main and run.reason is not None and run.reason.why == "server_silent"


def touched(run: Run, without: Container[int] = (), *, main: bool = True) -> tuple[bool, int]:
    """Кого ход обновлял: (сервер AWG, сколько шлюзов) — и того, на ком он не удался: прежнюю версию тот вернул сам, шагом
    хода не став. `without`, `main=False` — кроме названных: так узнают, кто вернулся."""
    tried = {int(s.slot) for s in run.steps if s.slot is not None}
    if run.failed_slot is not None:
        tried.add(int(run.failed_slot))
    slots = {n for n in tried if n not in without}
    # ступень не запустилась или не применилась — сервер не менялся, и возвращаться ему неоткуда
    server_too = main and (_guarded(run) or any(s.slot is None for s in run.steps))
    return server_too, len(slots)


def back_to(run: Run, fleet: Iterable[FleetGw]) -> str:
    """На какой выпуск вернулись те, кого ход обновлял: у шлюза прежний — свой (парк мог стоять вразнобой); выпуски
    разные — пусто."""
    server_too, _ = touched(run)
    slots = {int(s.slot) for s in run.steps if s.slot is not None} | ({int(run.failed_slot)} if run.failed_slot is not None
                                                                     else set())
    was = [str(run.prev)] if server_too or not slots else []
    was += [str(g.step.prev) for g in fleet
            if int(g.slot) in slots and g.step is not None and g.step.run == run.id and g.step.prev]
    was = was or [str(run.prev)]
    return was[0] if all(same(v, was[0]) for v in was) else ""


__all__ = ["Gw", "GwState", "Server", "ServerState", "active", "back_to", "behind", "gateway", "same", "server", "touched"]
