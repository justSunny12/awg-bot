"""_expiry.py — сроки: истекающие для панели и такт сроков.

Такт держит замок записи с первого чтения: продление, пришедшее между
чтением сроков и записью «истекла», ждёт конца такта, а не затирается им.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Final

from awgbot.agent.access.model import ProfileId
from awgbot.agent.subscription._period import DAY_S, expire, seconds
from awgbot.agent.subscription.model import Expiring, ExpiryReport, Tell

if TYPE_CHECKING:
    from awgbot.agent.subscription.ops import Subscription

# Месяцу порог «30 дней» не показывается никогда: месяц в 31 день получал
# «истекает через 30 дней» назавтра после продления.
MONTH_CUT_MINUTES: Final = 30 * 24 * 60


def limit_days(length_days: int) -> int | None:
    """Порог «истекает» по длине периода L (дней): L < 12 — всегда в перечне
    (`None`); иначе остаток ≤ max(⌊L/12⌋, 7) дней. Год → 30, месяц → 7."""
    if length_days < 12:
        return None
    return max(length_days // 12, 7)


def expiring(s: "Subscription") -> list[Expiring]:
    """Живые с конечным сроком, попавшие под порог панели; ближайшие первыми.
    У панели своё правило, у предупреждений — своё."""
    now = s.clock.now()
    states = s.store.states()
    out: list[Expiring] = []
    for facts in s.ports.profiles.owners():
        st = states.get(facts.profile)
        if not facts.active or st is None or not st.end:
            continue
        end = s.clock.parse(st.end)
        secs = int(seconds(now, end))
        if secs <= 0:
            continue
        length_days = int(seconds(s.clock.parse(st.start), end) // DAY_S) if st.start else 0
        limit = limit_days(length_days)
        if limit is None or secs <= limit * DAY_S:
            out.append(Expiring(profile=facts.profile, left_s=secs))
    out.sort(key=lambda e: e.left_s)
    return out


def tick(s: "Subscription") -> ExpiryReport:
    conf = s.conf()
    now = s.clock.now()
    expired: list[ProfileId] = []
    tell: list[Tell] = []
    with s.store.tx(immediate=True):
        states = s.store.states()
        for facts in s.ports.profiles.owners():
            st = states.get(facts.profile)
            if not facts.active or st is None or not st.end:
                continue
            pid = facts.profile
            end = s.clock.parse(st.end)
            secs = int(seconds(now, end))
            if secs <= 0:
                if st.status != "expired":
                    holders = expire(s, pid)
                    s.store.sub_set(pid, {"status": "expired"})
                    tell += [Tell(to="owner", what="expired", profile=pid),
                             Tell(to="admin", what="expired", profile=pid), *holders]
                    expired.append(pid)
                continue
            # пороги приближения — строго меньше длины периода. Проспал несколько —
            # говорится только о самом строгом, остальные молча помечаются: иначе
            # пришла бы простыня «30 дней» + «14» + «7» + «1» разом
            period_min = int(seconds(s.clock.parse(st.start), end) // 60) if st.start else 0
            mins_left = secs // 60
            crossed = {th for th in conf.thresholds
                       if th < period_min and mins_left <= th and th not in st.notified
                       and not (st.kind == "month" and th >= MONTH_CUT_MINUTES)}
            if not crossed:
                continue
            # отсрочку предлагают владельцу годовой подписки — раз за период
            offer = st.kind == "year" and not st.grace_used
            tightest = min(crossed)
            tell += [Tell(to="owner", what="expiring", profile=pid, minutes=mins_left, threshold=tightest,
                          grace_offer=offer),
                     Tell(to="admin", what="expiring", profile=pid, minutes=mins_left, threshold=tightest)]
            s.store.notified_put(pid, st.notified | crossed)     # все пересечённые, и пропущенные крупные
    return ExpiryReport(expired=expired, tell=tell)
