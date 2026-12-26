"""_view.py — чтения модуля subscription: подписка профиля, считанная на лету по часам агента.

Ничего не пишут. «Истекла» — записано тактом сроков либо конец уже прошёл по часам; остаток, можно ли
приостановить, когда приостановка кончится сама и замороженный остаток — тут же, чтобы экраны не
досчитывали их сами.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Callable, Sequence

from awgbot.agent.access.model import ProfileId
from awgbot.agent.subscription import _credit, _pause
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription._period import kinds, kinds_for, must, offer_days, time
from awgbot.agent.subscription._time import seconds
from awgbot.agent.subscription.model import (GRACE_DAYS, KIND_LABELS, PAUSE_MONTH, PAUSE_YEAR, Credit,
                                             GraceState, Kind, KindLabel, OwnerTerms, Pause, PauseMode, Rules, Status,
                                             Sub)
from awgbot.agent.subscription.store import State
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

_KINDS: tuple[Kind, ...] = ("day", "week", "month", "year", "never")
_MODES: tuple[PauseMode, ...] = ("user", "admin_fixed", "admin_open")


def _kind(raw: str | None) -> Kind | None:
    return next((k for k in _KINDS if k == raw), None)


def _mode(raw: str | None) -> PauseMode:
    return next((m for m in _MODES if m == raw), "user")


def _status(ctx: Ctx, st: State) -> Status:
    if st.status == "expired":
        return "expired"
    t = time(ctx)
    if st.end and seconds(t.local(st.end), t.now()) >= 0:
        return "expired"
    return "active"


def _pause_of(ctx: Ctx, st: State) -> Pause | None:
    if not st.paused or not st.pause_since:
        return None
    t = time(ctx)
    mode = _mode(st.pause_mode)
    since = t.local(st.pause_since)
    reserved = 0 if mode == "admin_open" else max(0, st.pause_reserved)
    until = None if mode == "admin_open" else Moment(t.moment(since + timedelta(days=reserved)))
    frozen = st.pause_saved_end if mode == "admin_open" else (t.days(st.end, -reserved) if st.end else None)
    frozen_s = max(0, int(seconds(since, t.local(frozen)))) if frozen else 0
    return Pause(mode=mode, since=Moment(t.moment(since)), reserved_days=reserved, until=until, frozen_s=frozen_s)


def sub(ctx: Ctx, profile: ProfileId, st: State | None,
        paused_reason: Callable[[ProfileId], bool] | None = None) -> Sub:
    if st is None:
        return Sub(profile=profile, kind=None, start=None, end=None, end_shown=None, status="active", left_s=0,
                   warned=False, grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=0,
                   pause_used=0, can_pause=False, can_resume=False)
    t = time(ctx)
    status = _status(ctx, st)
    # до настоящего конца: у открытой приостановки записанного конца нет, а остаток показывают и там,
    # где пауза скрыта от пользователя
    end = st.effective_end
    left = max(0, int(seconds(t.now(), t.local(end)))) if end and status == "active" else 0
    pause = _pause_of(ctx, st)
    return Sub(profile=profile, kind=_kind(st.kind), start=Moment(st.start) if st.start else None,
               end=Moment(st.end) if st.end else None,
               end_shown=Moment(st.effective_end) if st.effective_end else None, status=status, left_s=left,
               warned=bool(st.notified),
               grace=GraceState(used=st.grace_used, debt_s=max(0, st.grace_cut), offer_days=offer_days(ctx.conf, st)),
               pause=pause, pause_balance=max(0, st.pause_balance), pause_used=max(0, st.pause_used),
               can_pause=_pause.can_pause(ctx, profile, st, status == "expired", paused_reason),
               can_resume=pause is not None and pause.mode == "user")


def _hidden(ctx: Ctx, profile: ProfileId, mode: PauseMode | None, admin: Callable[[], bool]) -> bool:
    """Приостановку администратора, поставленную вместе с тихой блокировкой, владелец и держатель не видят —
    иначе она выдала бы молчащую блокировку. Правило одно — у модуля блокировок (`blocks.pause_shown`, оно же
    `Closure.shown`): вид приостановки скрыт, когда причина `paused` владельцу не видна. Оно не зависит от
    того, кто спрашивает, — потому не публичный показ, который спросил бы модуль прав второй раз. Своя пауза
    владельца не скрывается, и её показ блокировки не спрашивает; «администратор ли» — только тут, когда без
    этого не решить."""
    if mode is None or mode == "user" or admin():
        return False
    return not ctx.blocks.pause_shown(profile)


def _end_before(ctx: Ctx, st: State) -> Moment | None:
    """Конец, каким он был до приостановки: у открытой — сохранённый, у срочной записан уже сдвинутый. Его и видит тот,
    кому приостановка не видна: выросший в день блокировки срок выдал бы её."""
    end = st.effective_end
    if end and st.paused and _mode(st.pause_mode) == "admin_fixed":
        end = time(ctx).days(end, -max(0, st.pause_reserved))
    return Moment(end) if end else None


def get(ctx: Ctx, profile: ProfileId, admin: Callable[[], bool]) -> Sub:
    with ctx.store.snapshot():
        st = must(ctx, profile)
        got = sub(ctx, profile, st)
        if st is None or not _hidden(ctx, profile, None if got.pause is None else got.pause.mode, admin):
            return got
    end = _end_before(ctx, st)
    t = time(ctx)
    left = max(0, int(seconds(t.now(), t.local(end)))) if end and got.status == "active" else 0
    return replace(got, pause=None, end=end, end_shown=end, left_s=left)


def owner_terms(ctx: Ctx, profile: ProfileId, admin: Callable[[], bool]) -> OwnerTerms:
    with ctx.store.snapshot():
        st = must(ctx, profile)
        if st is None:
            return OwnerTerms(profile=profile, status="active", end=None, pause=None)
        terms = OwnerTerms(profile=profile, status=_status(ctx, st), end=Moment(st.end) if st.end else None,
                           pause=_mode(st.pause_mode) if st.paused else None)
        if not _hidden(ctx, profile, terms.pause, admin):
            return terms
    return replace(terms, pause=None, end=_end_before(ctx, st))


def many(ctx: Ctx, profiles: Sequence[ProfileId] | None) -> list[Sub]:
    """Подписки набора в порядке списка администратора; несуществующие номера пропускаются."""
    with ctx.store.snapshot():
        order = [int(p.id) for p in ctx.users.owners()]
        if profiles is None:
            ids = order
        else:
            want = {int(p) for p in profiles}
            ids = [p for p in order if p in want]
            for p in sorted(want - set(ids)):            # не владельцы (держатели) — после, если они есть
                try:
                    if not ctx.users.get(p).service:
                        ids.append(p)
                except ApiError:
                    continue
        states = ctx.store.states()
        paused = _PausedReasons(ctx)
        return [sub(ctx, p, states.get(p), paused) for p in ids]


class _PausedReasons:
    """Причина `paused` профилей списка — одним чтением масок закрытых профилей, и только если хоть одному профилю
    без неё не решить, можно ли приостановить: на профиль по чтению причин список был бы дороже на порядок. Без
    показа причин (`blocks.profiles`): ради него перечень спрашивал бы вид приостановки у каждого профиля с тихой
    блокировкой администратора, а списку нужна только сама причина."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx = ctx
        self._paused: frozenset[int] | None = None

    def __call__(self, profile: ProfileId) -> bool:
        if self._paused is None:
            self._paused = frozenset(int(p) for p in self._ctx.blocks.profiles_with("paused"))
        return int(profile) in self._paused


def credit_for(ctx: Ctx, profile: ProfileId | None, kind: Kind) -> Credit:
    state = None
    if profile is not None:
        with ctx.store.snapshot():
            state = must(ctx, profile)
    return _credit.credit(ctx.conf, state, kind)


def extend_kinds(ctx: Ctx, profile: ProfileId) -> list[Kind]:
    with ctx.store.snapshot():
        return kinds_for(ctx.conf, must(ctx, profile))


def kind_labels(ctx: Ctx) -> list[KindLabel]:
    labels = ctx.conf.get(KIND_LABELS)
    return [KindLabel(kind=k, label=str(labels.get(k, "")) if isinstance(labels, dict) else "")
            for k in kinds(ctx.conf)]


def rules(ctx: Ctx) -> Rules:
    return Rules(pause_month_days=int(ctx.conf.get(PAUSE_MONTH)), pause_total_days=int(ctx.conf.get(PAUSE_YEAR)),
                 grace_days=int(ctx.conf.get(GRACE_DAYS)))


__all__ = ["credit_for", "extend_kinds", "get", "kind_labels", "many", "owner_terms", "rules", "sub"]
