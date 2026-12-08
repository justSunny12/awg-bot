"""_period.py — границы периода: первый период, продление (и на идущей приостановке), правка дат,
отсрочка годовой; причина `expiry` при смене статуса.

Продление на приостановке. Срок на приостановке заморожен: замороженный конец `F` — у приостановки
владельца и срочной — записанный конец минус взятые дни `r`, у открытой — сохранённый конец. Продление в
момент `T` считается так, будто приостановку в `T` сняли и тут же вернули с тем же началом и видом:
`a` — её дни по факту на `T` (как у снятия), конец «если снять сейчас» `E = F + a`, новый конец `E'` —
по общему правилу от `T` с остатком `E − T`; записывается `F' = E' − a` (у владельца и срочной — в конец
`F' + r`, у открытой — в сохранённый конец). Поэтому «продлить, потом снять» и «снять, потом продлить»
в один момент дают один конец.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from awgbot.agent.access.model import ProfileId
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.subscription import _credit, _say
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription._time import DAY_S, Time, ceil_days, seconds
from awgbot.agent.subscription.model import (DEBT, FOREVER, GRACE_DAYS, KIND, KIND_MIN_DAYS, KINDS, NO_OFFER,
                                             NO_PROFILE, PAUSE_MONTH, PAUSE_YEAR, TELL_GRACE, UNLIMITED, Credit,
                                             DatesSet, Extended, GraceTaken, Kind, Status)
from awgbot.agent.subscription.store import State
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

_KINDS: tuple[Kind, ...] = ("day", "week", "month", "year", "never")


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def kinds(conf: Conf) -> list[Kind]:
    """Виды периода установки в порядке настройки; незнакомые слова пропускаются."""
    out: list[Kind] = []
    for k in conf.get(KINDS):
        found = next((x for x in _KINDS if x == str(k)), None)
        if found is not None and found not in out:
            out.append(found)
    return out


def time(ctx: Ctx) -> Time:
    return Time(ctx.clock, ctx.conf)


def remaining(ctx: Ctx, st: State) -> int:
    if not st.end:
        return 0
    t = time(ctx)
    return max(0, int(seconds(t.now(), t.local(st.end))))


def debt_days(st: State) -> int:
    """Долг отсрочки в полных днях."""
    return int(st.grace_cut) // DAY_S


def kinds_for(conf: Conf, st: State | None) -> list[Kind]:
    """Какие виды периода продление даёт этой подписке сейчас — в порядке настроек.

    Подписке без срока — никакие: срок ей задаёт правка дат. Идущая приостановка (любая, открытая
    администратором тоже) перечень не сужает. Вид `never` продлением не дают никому: бессрочной подписку
    делает правка дат. Долг отсрочки вычитается из нового периода, поэтому вид годится, только если его
    наименьшая длина больше долга в полных днях, — иначе новый период ушёл бы в минус."""
    if st is None or not st.effective_end:
        return []
    debt = debt_days(st)
    return [k for k in kinds(conf) if k != "never" and KIND_MIN_DAYS.get(k, 0) > debt]


def must(ctx: Ctx, profile: ProfileId) -> State | None:
    """Строка срока профиля; профиля нет — `failed{no_profile}` (его отказ модулем профилей)."""
    st = ctx.store.state(profile)
    if st is None:
        ctx.users.get(profile)
    return st


# ── причина `expiry` ─────────────────────────────────────────────────────────

def expire(ctx: Ctx, profile: ProfileId, *, quiet: bool = False) -> None:
    """Причина `expiry` — на профиль и все его устройства; держателям — доступ закрыт."""
    _say.reason(ctx, profile, "expiry", True)
    if quiet:
        return
    for d, t in _say.holders(ctx, profile):
        ctx.events.emit(ev.evt_subscription_expired, "", {"profile": _say.ref(ctx, profile),
                                                          "device": _say.device_ref(d)}, to=[t], actions=[])


def reactivate(ctx: Ctx, profile: ProfileId) -> None:
    """Снять `expiry` — именно её, не «разблокировать всё»; ждущие «истекла» сняты у всех; держателю — «доступ
    вернулся», только если устройство открыто совсем (на идущей приостановке — не вернулся)."""
    _say.reason(ctx, profile, "expiry", False)
    _say.withdraw(ctx, profile, expired=True)
    st = ctx.store.state(profile)
    variant = "forever" if st is None or not st.effective_end else "dated"
    for d, t in _say.holders(ctx, profile):
        if _say.open_completely(ctx, d):
            ctx.events.emit(ev.evt_subscription_extended, variant,
                            {"profile": _say.ref(ctx, profile), "device": _say.device_ref(d),
                             "at": time(ctx).moment()}, to=[t])


def _extended(ctx: Ctx, profile: ProfileId, end: str | None, c: Credit | None) -> None:
    """Владельцу — продлено. Счёт приостановки после оплаты — полями события; полный размер начисления —
    той же настройкой и при тех же условиях, что у строки счёта на экране."""
    t = _say.owner(ctx, profile)
    if t is None:
        return
    body: dict[str, object] = {"profile": _say.ref(ctx, profile), "at": time(ctx).moment()}
    if c is not None and c.kind in ("year", "month"):
        body["credit_kind"] = str(c.kind)
        body["credit_reason"] = str(c.reason)
        body["credit_before"] = int(c.before)
        body["credit_after"] = int(c.after)
        body["credit_cap"] = int(c.cap)
        body["credit_full"] = 0 if c.reason in ("expired", "grace", "cap") else int(
            ctx.conf.get(PAUSE_YEAR) if c.kind == "year" else ctx.conf.get(PAUSE_MONTH))
    if end is None:
        ctx.events.emit(ev.evt_subscription_extended, "forever", body, to=[t])
    else:
        body["end"] = end
        ctx.events.emit(ev.evt_subscription_extended, "dated", body, to=[t])


# ── первый период ────────────────────────────────────────────────────────────

def start(ctx: Ctx, profile: ProfileId, kind: Kind | None) -> Extended:
    if kind is not None and kind not in kinds(ctx.conf):
        raise failed(KIND, kind=kind)
    credit = _credit.credit(ctx.conf, None, kind or "never")       # первый оплаченный период
    if kind is None:
        return Extended(end=None, credit=credit)                   # без срока: строка не заводится
    t = time(ctx)
    now = t.now()
    end = None if kind == "never" else t.moment(t.shift(now, kind))
    with ctx.store.tx():
        ctx.store.sub_start(profile, t.moment(now), end, kind)
        if credit.after:
            ctx.store.balance_put(profile, credit.after)
    return Extended(end=Moment(end) if end else None, credit=credit)


# ── продление ────────────────────────────────────────────────────────────────

def extend(ctx: Ctx, profile: ProfileId, kind: Kind, keep_remainder: bool, notify: bool) -> Extended:
    conf = ctx.conf
    if kind not in kinds(conf):
        raise failed(KIND, kind=kind)               # слова отказа называют вид периода
    store, t = ctx.store, time(ctx)
    with store.tx(immediate=True):
        st = must(ctx, profile)
        # правило продления — до любых изменений: отказ ничего не трогает
        if st is None or not st.effective_end:
            raise failed(UNLIMITED)
        if kind == "never":
            raise failed(FOREVER)
        if kind not in kinds_for(conf, st):
            raise failed(DEBT, days=debt_days(st))
        now = t.now()
        at = t.moment(now)
        if st.paused and st.pause_since:
            end_m, credit = _extend_paused(ctx, st, kind, keep_remainder, now)
        else:
            extra = remaining(ctx, st) if keep_remainder else 0
            credit = _credit.credit(conf, st, kind)      # по состоянию до продления
            # долг отсрочки вычитается из нового периода; вид длиннее долга (проверено выше) — в минус
            # не уходим
            end_m = t.moment(t.shift(now, kind, extra - st.grace_cut))
            store.sub_archive(profile, "renewed", at)
            store.grace_archive(profile, "new_period", at)
            store.pause_archive(profile, "new_period", at)
            store.balance_put(profile, credit.after)     # счёт — заново
            store.sub_set(profile, {"period_start": at, "period_end": end_m, "period_kind": kind,
                                    "status": "active"})
            store.notified_put(profile, frozenset())     # новый период — пороги заново
        ctx.traffic.period_reset(profile)                # периодный трафик — заново, месячный — нет
        if st.status == "expired":
            reactivate(ctx, profile)
        if notify:
            _extended(ctx, profile, end_m, credit)
    return Extended(end=Moment(end_m) if end_m else None, credit=credit)


def _extend_paused(ctx: Ctx, st: State, kind: Kind, keep_remainder: bool,
                   now: datetime) -> tuple[str | None, Credit]:
    """Продление на идущей приостановке; ответ — (конец, каким его покажет карточка; начисление)."""
    store, t, conf = ctx.store, time(ctx), ctx.conf
    profile = st.profile
    since = t.local(str(st.pause_since))
    mode = st.pause_mode or "user"
    a = ceil_days(seconds(since, now))
    reserved = 0 if mode == "admin_open" else max(0, st.pause_reserved)
    if mode != "admin_open":
        a = max(0, min(a, reserved))
    frozen = st.pause_saved_end if mode == "admin_open" else (t.days(st.end, -reserved) if st.end else None)
    if frozen is None:
        raise failed(UNLIMITED)
    e = t.local(frozen) + timedelta(days=a)
    extra = max(0, int(seconds(now, e))) if keep_remainder else 0
    # счёт — «как после снятия»: неиспользованные взятые дни приостановки владельца вернулись
    back = reserved - a if mode == "user" else 0
    credit = _credit.credit(conf, st, kind, balance=st.pause_balance + back)
    new_end = t.shift(now, kind, extra - st.grace_cut)
    frozen_new = new_end - timedelta(days=a)
    at = t.moment(now)
    code = store.code_of(profile)
    store.sub_archive(profile, "renewed", at)
    store.grace_archive(profile, "new_period", at)
    store.pause_snapshot(profile, "new_period", at)     # дни до продления — закрываемому периоду
    # идущая приостановка снова держит свои неиспользованные дни; израсходованное в новом периоде — от `T`
    store.pause_put(profile, since=str(st.pause_since), reserved=st.pause_reserved, used=0,
                    balance=max(0, credit.after - back), mode=mode,
                    saved_end=t.moment(frozen_new) if mode == "admin_open" else None, code=code)
    end = None if mode == "admin_open" else t.moment(frozen_new + timedelta(days=reserved))
    store.sub_set(profile, {"period_start": at, "period_end": end, "period_kind": kind, "status": "active"})
    store.notified_put(profile, frozenset())
    shown = t.moment(frozen_new) if mode == "admin_open" else end
    return shown, credit


# ── правка дат ───────────────────────────────────────────────────────────────

def dates_put(ctx: Ctx, profile: ProfileId, start: Moment, end: Moment | None, notify: bool,
              owner_words: bool = True) -> DatesSet:
    """Даты как есть; `owner_words` — сказать ли владельцу (дни объявления говорит само объявление).

    Момент провода приходит с любым смещением, а база сравнивает моменты строками — даты приводятся к
    поясу хранения до записи и до сравнения «изменилось ли»: тот же момент в другом поясе — не правка."""
    t = time(ctx)
    start = Moment(t.moment(t.local(start)))
    end = Moment(t.moment(t.local(end))) if end is not None else None
    with ctx.store.tx(immediate=True):
        prof = ctx.users.get(profile)
        if prof.service:
            raise failed(NO_PROFILE)
        ctx.store.sub_row(profile)
        st = ctx.store.state(profile)
        assert st is not None
        was_expired = st.status == "expired"
        now_expired = end is not None and seconds(t.local(end), t.now()) >= 0
        status: Status = "expired" if now_expired else "active"
        changed = (st.start, st.effective_end) != (start, end)
        if st.open_admin:
            # открытая приостановка: конец пуст, настоящий — сохранённый; его и правим (запись в конец
            # выход из приостановки затёр бы сохранённым)
            ctx.store.sub_set(profile, {"period_start": start, "status": status})
            ctx.store.saved_end_put(profile, end)
        else:
            ctx.store.sub_set(profile, {"period_start": start, "period_end": end, "status": status})
        ctx.store.notified_put(profile, frozenset())     # период сменился — пороги заново
        say = notify and owner_words
        if was_expired and not now_expired:
            reactivate(ctx, profile)
            if say:
                _extended(ctx, profile, end, None)
        elif not was_expired and now_expired:
            expire(ctx, profile)
            o = _say.owner(ctx, profile) if say else None
            if o is not None:
                ctx.events.emit(ev.evt_subscription_expired, "", {"profile": _say.ref(ctx, profile)}, to=[o],
                                actions=["open:subscription"])
        elif say and changed:
            o = _say.owner(ctx, profile)
            if o is not None:
                fields: dict[str, object] = {"profile": _say.ref(ctx, profile), "at": t.moment()}
                if end:
                    fields["end"] = str(end)
                ctx.events.emit(ev.evt_subscription_period_changed, "", fields, to=[o])
    return DatesSet(start=start, end=end, status=status)


# ── отсрочка ─────────────────────────────────────────────────────────────────

def offer_days(conf: Conf, st: State | None) -> int:
    """На сколько дней владелец может взять отсрочку сейчас: годовая, живая, со сроком, раз за период."""
    if st is None or st.status == "expired" or st.grace_used or st.kind != "year" or not st.end:
        return 0
    return int(conf.get(GRACE_DAYS))


def grace_take(ctx: Ctx, profile: ProfileId, by_admin: bool) -> GraceTaken:
    """Долг фиксируется снимком в секундах — вычтется при следующем продлении."""
    t = time(ctx)
    with ctx.store.tx(immediate=True):
        st = must(ctx, profile)
        days = offer_days(ctx.conf, st)
        if st is None or not days or not st.end:
            raise failed(NO_OFFER)
        new_end = t.days(st.end, days)
        ctx.store.sub_set(profile, {"period_end": new_end})
        ctx.store.grace_put(profile, True, days * DAY_S)
        if ctx.conf.get(TELL_GRACE) and not by_admin:
            ctx.events.emit(ev.evt_subscription_grace_taken, "", {"profile": _say.ref(ctx, profile), "days": days})
    return GraceTaken(until=Moment(new_end), days=days)


__all__ = ["dates_put", "debt_days", "expire", "extend", "failed", "grace_take", "kinds", "kinds_for", "must",
           "offer_days", "reactivate", "remaining", "start", "time"]
