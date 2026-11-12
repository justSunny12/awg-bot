"""_contract.py — прежние объекты тел копий — типами договора.

Тела отвечают строками и словарями прежнего слоя: моменты — как записаны,
подпись копии и ожидание шлюзов — своими фактами, план и итог восстановления —
словарями, которые читают ещё и инструменты терминала. Здесь — только перевод:
момент, который не разбирается, — «нет момента» (строка раздела и подпись
копии без него), значения вне перечней договора в ответ не идут.
"""
from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any, Final, Mapping, cast, get_args

from awgbot.agent.backups import _plantypes
from awgbot.agent.backups._slots import BackupBusy
from awgbot.agent.backups._slots import Caption as BodyCaption
from awgbot.agent.backups._wait import Back
from awgbot.agent.backups.model import (Busy, Caption, EventKind, EventWhy, GatewayRef, LostDevice, Made, Offline,
                                        PlanLine, ReleaseKind, ReleaseStep, RestoreCode, RestoreDone, RestoreFailed,
                                        RestoreMerge, RestorePlan, RestoreReport, SlotCase, SlotPlan, SlotRow, SlotState,
                                        WaitFact)
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups

Rec = Mapping[str, Any]

_EVENTS: Final = frozenset(get_args(EventKind))
_LINES: Final = frozenset(get_args(PlanLine))
_CASES: Final = frozenset(get_args(SlotCase))
_STATES: Final = frozenset(get_args(SlotState))
_RELEASES: Final = frozenset(get_args(ReleaseKind))
_CODES: Final = frozenset(get_args(RestoreCode))
_SLOTS: Final = range(1, 65)                         # номер слота договора


def moment(clock: Clock, value: object) -> Moment | None:
    """Момент хранения в одной форме договора; пусто или не разбирается — `None`."""
    if not value:
        return None
    try:
        return clock.moment(clock.parse(str(value)))
    except (ValueError, OverflowError):
        return None


def _text(value: object) -> str:
    return "" if value is None else str(value)


# ── раздел копий и подпись копии ─────────────────────────────────────────────

def busy(b: BackupBusy) -> Busy:
    """Кто держит копию: приглашение пары — без слота (имени у него нет: слова
    рисует тот, кто показывает); подключение командой; смена ключей линка."""
    if b.joining and not b.slot:
        return Busy(kind="pair", slot=None, name="")
    return Busy(kind="join" if b.joining else "rekey", slot=int(b.slot), name=str(b.name))


def slot_row(clock: Clock, row: tuple[Any, ...]) -> SlotRow | None:
    slot, name, label, state, seen, keep_at = row
    if state not in _STATES:
        return None
    return SlotRow(slot=int(slot), name=_text(name), label=_text(label), state=cast(SlotState, state),
                   seen=moment(clock, seen), keep_at=moment(clock, keep_at))


def caption(clock: Clock, cap: BodyCaption, due: Rec | None) -> Caption:
    """Подпись копии. Причина копии по событию у тела теряет номер снятого слота
    (ссылки на него нет), договор его называет: номер — из той же отметки, в том
    же порядке, в каком её читало тело."""
    gateways, offline = [], []
    for g in cap.gateways:
        ref = GatewayRef(slot=int(g.slot), name=_text(g.name), label=_text(g.label))
        gateways.append(ref)
        if g.offline is not None:
            seen, keep_at = moment(clock, g.offline[0]), moment(clock, g.offline[1])
            if seen is not None and keep_at is not None:
                offline.append(Offline(gateway=ref, seen=seen, keep_at=keep_at))
    marks = [w for w in ((due or {}).get("why") or []) if isinstance(w, dict)]
    why = []
    for w, mark in zip(cap.why, marks):
        if w.kind not in _EVENTS:
            continue
        ref_or_none = None
        slot = int(mark.get("slot") or 0) if w.name else 0
        if slot in _SLOTS:
            ref_or_none = GatewayRef(slot=slot, name=_text(w.name), label=_text(w.label), live=bool(w.slot))
        why.append(EventWhy(kind=cast(EventKind, w.kind), gateway=ref_or_none))
    return Caption(gateways=gateways, offline=offline, why=why)


def made(paths: list[str], made_at: Moment, cap: Caption, partial: bool) -> Made:
    return Made(names=[os.path.basename(p) for p in paths], partial=bool(partial), made_at=made_at, caption=cap)


# ── план и итог восстановления ───────────────────────────────────────────────

def release_step(rel: object) -> ReleaseStep | None:
    """Переход на выпуск копии из итога плана выпуска (без объекта выпуска); не
    считался — `None`. Вид пусто — «та же версия», как его читает подготовка."""
    if not isinstance(rel, dict) or not rel:
        return None
    kind = str(rel.get("kind") or "same")
    if kind not in _RELEASES:
        return None
    return ReleaseStep(kind=cast(ReleaseKind, kind), tag=_text(rel.get("tag")), version=_text(rel.get("version")),
                       installed=_text(rel.get("from")), digest=_text(rel.get("digest")),
                       withdrawn=_text(rel.get("withdrawn"))[:500])


def _slot_plans(items: object) -> list[SlotPlan]:
    out = []
    for s in items if isinstance(items, list) else []:
        if not isinstance(s, dict) or s.get("case") not in _CASES or int(s.get("slot") or 0) not in _SLOTS:
            continue
        out.append(SlotPlan(slot=int(s["slot"]), case=cast(SlotCase, s["case"]), name=_text(s.get("name")),
                            label=_text(s.get("label")), link_if=_text(s.get("link_if"))))
    return out


def plan(d: dict[str, Any]) -> RestorePlan:
    """План для вопроса — тот, что тело отдало словарём (и что отложено с копией)."""
    p = _plantypes.Plan.from_dict(d)
    profiles, devices = (tuple(p.replaced) + (0, 0))[:2]
    return RestorePlan(line=cast(PlanLine, p.line), empty=bool(p.empty),
                       slots=_slot_plans([vars(s) for s in p.slots]),
                       replaced_profiles=int(profiles), replaced_devices=int(devices),
                       expired_now=int(p.expired_now), host_copy=_text(p.host_copy), host_cur=_text(p.host_cur),
                       first_slot_back=bool(p.first_slot_back), created_at=_text(p.created_at)[:40],
                       release=release_step(p.release))


def _merge(m: object) -> RestoreMerge | None:
    if not isinstance(m, dict) or m.get("line") not in _LINES:
        return None
    lost = [LostDevice(device=_text(d.get("device")), profile=_text(d.get("client")), address=_text(d.get("address")))
            for d in m.get("lost") or [] if isinstance(d, dict)]
    return RestoreMerge(line=cast(PlanLine, m["line"]), empty=bool(m.get("empty")),
                        created_at=_text(m.get("created_at"))[:40], slots=_slot_plans(m.get("slots")), lost=lost,
                        expired=int(m.get("expired") or 0))


def restore_done(failed: Rec, done: object) -> RestoreDone | None:
    """Маркеры восстановления этого старта: отказ (`failed` — его слова, `code` —
    код причины) и итог; ни того, ни другого — `None`. Код вне перечня договора
    (маркер другого выпуска) и маркер без кода — пусто: слова отказа те же."""
    no, code = None, ""
    if failed.get("failed"):
        no = RestoreFailed(detail=_text(failed["failed"])[:1000], release=_text(failed.get("release")),
                           installed=_text(failed.get("from")))
        code = _text(failed.get("code"))
        code = code if code in _CODES else ""
    yes = None
    if isinstance(done, dict) and done:
        yes = RestoreReport(created_at=_text(done.get("created_at"))[:40], source=_text(done.get("source"))[:255],
                            version=_text(done.get("version")), merge=_merge(done.get("merge")))
    if no is None and yes is None:
        return None
    return RestoreDone(failed=no, done=yes, code=cast(RestoreCode, code))


def merge_rec(report: RestoreMerge) -> dict[str, Any]:
    """Итог восстановления договора — в отчёт, каким его читает ожидание шлюзов."""
    return {"line": report.line, "empty": report.empty, "created_at": report.created_at,
            "slots": [{"slot": s.slot, "case": s.case, "name": s.name, "label": s.label, "link_if": s.link_if}
                      for s in report.slots]}


# ── ожидание шлюзов после восстановления ─────────────────────────────────────

def _ref(m: Backups, b: Back) -> GatewayRef:
    """Шлюз факта: слот есть — его нынешнее имя и подпись, снят — как в отчёте
    восстановления, без ссылки на карточку."""
    gw = m.p.slots.gateway(b.slot)
    if gw is not None:
        return GatewayRef(slot=int(b.slot), name=_text(m.p.slots.name(gw)), label=_text(gw.label))
    return GatewayRef(slot=int(b.slot), name=_text(b.rec.get("name")), label=_text(b.rec.get("label")), live=False)


def back(m: Backups, b: Back) -> WaitFact:
    return WaitFact(kind="back", gateway=_ref(m, b), link_if=_text(b.rec.get("link_if")))


def not_back(m: Backups, b: Back, empty: bool) -> WaitFact:
    return WaitFact(kind="not_back", gateway=_ref(m, b), empty=bool(empty), link_if=_text(b.rec.get("link_if")),
                    bot=_text(m.p.slots.bot(b.slot)), no_bot=bool(m.p.slots.no_bot(b.slot)))
