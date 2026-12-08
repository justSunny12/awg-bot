"""_expiry.py — сроки: истекающие для панели и такт сроков.

Такт держит замок записи с первого чтения: продление, пришедшее между чтением сроков и записью
«истекла», ждёт конца такта, а не затирается им.

Тихий проход (сверка после восстановления) сверх перехода «жива → истекла» ставит и снимает причину
`expiry` ровно по статусу: слияние копии другой линии даёт расхождения, которых обычный такт не видит
(он пишет только переход) — истёкший профиль с открытым устройством или живой с закрытым навсегда.
Операции блокировок идемпотентны: совпавшая причина не меняется.
"""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.agent.access.model import ProfileId
from awgbot.agent.subscription import _say
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription._period import expire, time
from awgbot.agent.subscription._time import DAY_S, seconds
from awgbot.agent.subscription.model import GRACE_DAYS, THRESHOLDS, Expiring
from awgbot.proto import events as ev

# Месяцу порог «30 дней» не показывается никогда: месяц в 31 день получал «истекает через 30 дней»
# назавтра после продления.
MONTH_CUT_MINUTES: Final = 30 * 24 * 60


def limit_days(length_days: int) -> int | None:
    """Порог «истекает» по длине периода L (дней): L < 12 — всегда в перечне (`None`); иначе остаток
    ≤ max(⌊L/12⌋, 7) дней. Год → 30, месяц → 7."""
    if length_days < 12:
        return None
    return max(length_days // 12, 7)


def expiring(ctx: Ctx) -> list[Expiring]:
    """Живые с конечным сроком, попавшие под порог панели; ближайшие первыми. У панели своё правило, у
    предупреждений — своё."""
    t = time(ctx)
    now = t.now()
    with ctx.store.snapshot():
        states = ctx.store.states()
        owners = ctx.users.owners()
    out: list[Expiring] = []
    for prof in owners:
        st = states.get(int(prof.id))
        if prof.state != "active" or st is None or not st.end:
            continue
        end = t.local(st.end)
        secs = int(seconds(now, end))
        if secs <= 0:
            continue
        length_days = int(seconds(t.local(st.start), end) // DAY_S) if st.start else 0
        limit = limit_days(length_days)
        if limit is None or secs <= limit * DAY_S:
            out.append(Expiring(profile=prof.id, left_s=secs))
    out.sort(key=lambda e: e.left_s)
    return out


def _thresholds(ctx: Ctx) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for item in ctx.conf.get(THRESHOLDS):
        try:
            minutes, label = item
            out.append((int(minutes), str(label)))
        except (TypeError, ValueError):
            continue
    return out


def _label(thresholds: list[tuple[int, str]], minutes: int, threshold: int) -> str:
    """Подпись достигнутого порога, какой её записал человек; проспали порог (осталось меньше) или
    подписи нет — пусто: слова по остатку строит показ."""
    if minutes >= threshold:
        for th, label in thresholds:
            if th == threshold:
                return label
    return ""


def tick(ctx: Ctx, quiet: bool, profiles: Sequence[ProfileId] | None = None) -> list[ProfileId]:
    """Такт сроков (`profiles` — только эти). `quiet` — без слов: пересечённые пороги помечаются
    сказанными молча, причина `expiry` сверяется со статусом."""
    t = time(ctx)
    want = None if profiles is None else {int(p) for p in profiles}
    thresholds = _thresholds(ctx)
    expired: list[ProfileId] = []
    with ctx.store.tx(immediate=True):
        now = t.now()
        states = ctx.store.states()
        for prof in ctx.users.owners():
            pid = int(prof.id)
            if want is not None and pid not in want:
                continue
            st = states.get(pid)
            if prof.state != "active":
                continue
            lapsed = st is not None and bool(st.end) and int(seconds(now, t.local(str(st.end)))) <= 0
            if quiet:
                _say.reason(ctx, pid, "expiry", st is not None and (st.status == "expired" or lapsed))
            if st is None or not st.end:
                continue
            end = t.local(st.end)
            secs = int(seconds(now, end))
            if lapsed:
                if st.status != "expired":
                    ctx.store.sub_set(pid, {"status": "expired"})
                    if not quiet:                        # владельцу, администратору, затем держателям
                        to = _say.to(ctx, pid, "user")
                        if to is not None:
                            ctx.events.emit(ev.evt_subscription_expired, "", {"profile": _say.ref(ctx, pid)},
                                            to=[to], actions=["open:subscription"])
                        ctx.events.emit(ev.evt_subscription_expired, "", {"profile": _say.ref(ctx, pid)},
                                        actions=["do:extend"])
                        expire(ctx, pid)                 # тихому причину уже поставила сверка выше
                    expired.append(prof.id)
                continue
            # пороги приближения — строго меньше длины периода. Проспал несколько — говорится только о
            # самом строгом, остальные молча помечаются: иначе пришла бы простыня «30 дней» + «14» +
            # «7» + «1» разом
            period_min = int(seconds(t.local(st.start), end) // 60) if st.start else 0
            mins_left = secs // 60
            crossed = {th for th, _label_ in thresholds
                       if th < period_min and mins_left <= th and th not in st.notified
                       and not (st.kind == "month" and th >= MONTH_CUT_MINUTES)}
            if not crossed:
                continue
            ctx.store.notified_put(pid, st.notified | frozenset(crossed))  # все пересечённые, и пропущенные крупные
            if quiet:
                continue
            tightest = min(crossed)
            fields: dict[str, object] = {"profile": _say.ref(ctx, pid), "left": int(mins_left) * 60,
                                         "label": _label(thresholds, mins_left, tightest)}
            to = _say.to(ctx, pid, "user")
            if to is not None:
                # отсрочку предлагают владельцу годовой подписки — раз за период
                if st.kind == "year" and not st.grace_used:
                    ctx.events.emit(ev.evt_subscription_expires_soon, "grace_offer",
                                    {**fields, "grace_days": int(ctx.conf.get(GRACE_DAYS))}, to=[to])
                else:
                    ctx.events.emit(ev.evt_subscription_expires_soon, "plain", fields, to=[to],
                                    actions=["open:subscription"])
            ctx.events.emit(ev.evt_subscription_expires_soon, "plain", fields, actions=["do:extend"])
    return expired


__all__ = ["MONTH_CUT_MINUTES", "expiring", "limit_days", "tick"]
