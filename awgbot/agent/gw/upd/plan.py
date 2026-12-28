"""plan.py — проверки команды обновления и ступень.

Сервер называет только тег; шлюз проверяет сам: цель не старше установленного (обновление только вперёд — назад
шлюз возвращается только по слову сервера `upd_revert`), свежий список выпусков (`updates.check`, GitHub), сборка из
выпуска, выпуск есть и его метаданные прочитаны, та же линия выпусков, не за пропущенным выпуском, digest архива
совпал с названным сервером, поколение AmneziaWG не ниже своего; ступень — сама цель, а если на неё ставится только
с минимума (`requires`) — ступень своей линии к ней (`updates.pick`, ниже цели) или сам минимум (на него не встать
без его минимума — тот, и так по цепочке). Снятый и предварительный выпуск — не ступень. Условий «нужен сервер новее»
и «нужен шлюз новее» нет: внутри линии выпуски совместимы.

Почему на выпуск не встать, говорит `updates.gate`; выпуск без прочитанных метаданных он называет «другой линией»
без линии (линии без метаданных не узнать) — это причина `meta` (у промежуточного выпуска — `barrier`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from awgbot.agent.gw.upd.ack import Why, installed
from awgbot.agent.gw.upd.ctx import Ctx, log
from awgbot.agent.gw.upd.store import Rec
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates.model import Gate, ReleaseRef
from awgbot.agent.wire.gwchan.reasons import UpdWhy
from awgbot.common.version import numbers
from awgbot.proto.errors import ApiError
from awgbot.proto.types import sys_text

Outcome = Literal["step", "done", "refused", "failed"]


@dataclass(frozen=True)
class Plan:
    outcome: Outcome
    step: ReleaseRef | None = None
    why: Why | None = None


def said(e: HostRefused | ApiError) -> str:
    """Текст системы из отказа соседа обрезанным: у службы хоста — её `detail`, у операции агента — `detail`
    данных отказа."""
    return sys_text(e.refusal.detail if isinstance(e, HostRefused) else e.data.get("detail") or "")


def refused_code(e: HostRefused | ApiError) -> str:
    """Код из отказа соседа: причина службы хоста (нет — вид её отказа), у операции агента — `why` данных
    (нет — имя отказа)."""
    if isinstance(e, HostRefused):
        return e.refusal.why or e.refusal.code
    return str(e.data.get("why") or "") or e.name


def _refused(code: UpdWhy, k: str = "", n: int = 0, detail: str = "", generation: int = 0) -> Plan:
    return Plan("refused", why=Why(code, k=k, n=n, detail=detail, generation=generation))


def _no_meta(g: Gate | None) -> bool:
    return g is not None and g.why == "line" and not g.need


def plan(ctx: Ctx, cmd: Rec) -> Plan:
    """Ступень к цели команды либо итог без установки. Ходит на GitHub (`updates.check`)."""
    u = ctx.updates
    target = str(cmd.get("target") or "")
    inst_text = installed(ctx)
    inst, want = numbers(inst_text), numbers(target)
    if not inst or not want:
        return _refused("version")
    if want < inst:
        return _refused("older", k=inst_text)
    if want == inst:
        return Plan("done")
    try:
        checked = u.check()
    except (HostRefused, ApiError) as e:
        return Plan("failed", why=Why("fetch", detail=said(e)))
    if checked.failed:
        return Plan("failed", why=Why("fetch"))
    g = u.gate(target)
    if g is not None and g.why == "not_release":
        return _refused("not_release", k=inst_text)
    rels = u.releases() or []
    ref = next((r for r in rels if numbers(r.tag) == want), None)
    if ref is None:
        return _refused("no_release", k=target)
    if _no_meta(g):
        return _refused("meta", k=ref.tag)
    if g is not None and g.why == "line":
        return _refused("line", k=g.need)
    barrier = next((r for r in rels if inst < numbers(r.tag) < want and _no_meta(u.gate(r.tag))), None)
    if barrier is not None:
        return _refused("barrier", k=barrier.tag)
    sent = str(cmd.get("digest") or "")
    if sent and (not ref.sha256 or ref.sha256 != sent):
        return _refused("digest", k=ref.tag)
    if g is not None and g.why == "generation":
        # `n` — поколение выпуска (так его называет провод), поколение шлюза — в записи рядом: «выпуск нёс N,
        # шлюз — M» — факт сверки, позже его не собрать
        return _refused("generation", n=ref.generation, generation=int(g.need) if g.need.isdigit() else 0)
    if g is not None and g.why == "older":
        return _refused("older", k=inst_text)
    if g is not None and g.why == "requires":
        step = _ladder(ctx, rels, inst, want, g.need)
        if step is None:
            return _refused("no_step", k=g.need)
        log.info("набор: до %s — через ступень %s", ref.tag, step.tag)
        return Plan("step", step=step)
    return Plan("step", step=ref)


def _ladder(ctx: Ctx, rels: list[ReleaseRef], inst: tuple[int, ...], want: tuple[int, ...],
            need: str) -> ReleaseRef | None:
    """Ступень к цели, на которую ставится только с минимума `need`: ступень своей линии по списку (с цепочкой
    минимумов), если она ниже цели; иначе — сам минимум. Ступень линии ищется к новейшему выпуску, и выпуск выше цели
    со своим недостижимым минимумом уводит её мимо цели — тогда цепочку минимумов вниз проходим сами: каждый
    следующий ниже прежнего и выше стоящего."""
    u = ctx.updates
    picked = u.pick()
    if picked is not None and inst < numbers(picked.tag) < want and u.gate(picked.tag) is None:
        return picked
    top, floor = want, numbers(need)
    while inst < floor < top:
        direct = next((r for r in rels if numbers(r.tag) == floor), None)
        if direct is None or direct.not_target:
            return None
        g = u.gate(direct.tag)
        if g is None:
            return direct
        if g.why != "requires":
            return None
        top, floor = floor, numbers(g.need)
    return None


__all__ = ["Outcome", "Plan", "plan"]
