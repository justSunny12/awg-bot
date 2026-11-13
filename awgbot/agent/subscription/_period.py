"""_period.py — границы периода: первый период, продление, правка дат, сдвиг на
N дней перечню профилей, отсрочка годовой; причина `expiry` при смене статуса.

Время. Месяц и год сдвигает функция сборки (`Clock.shift`), дни — здесь, но в
поясе показа, как и она: момент из базы (пояс хранения) переводится в пояс
«сейчас» часов, иначе через переход на летнее время срок уезжал бы на час.
Разности моментов — по абсолютному времени (`seconds`).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from awgbot.agent.access.model import ProfileId
from awgbot.agent.subscription import _credit
from awgbot.agent.subscription.model import (DEBT, FOREVER, KIND, KIND_MIN_DAYS, NO_OFFER, NO_PROFILE, OPEN_PAUSE,
                                             UNLIMITED,
                                             DatesSet, DaysAdded, DaysPlan, Extended, Kind, Status, Tell)
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.subscription.ops import Conf, Subscription
    from awgbot.agent.subscription.store import State

DAY_S = 86400


def failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


# ── время ────────────────────────────────────────────────────────────────────

def local(s: "Subscription", moment: str) -> datetime:
    """Момент хранения — в поясе показа (пояс «сейчас» часов сборки)."""
    return s.clock.parse(moment).astimezone(s.clock.now().tzinfo)


def seconds(since: datetime, until: datetime) -> float:
    """Секунды от `since` до `until` по абсолютному времени."""
    return until.timestamp() - since.timestamp()


def ceil_days(secs: float) -> int:
    return int(math.ceil(secs / float(DAY_S)))


def remaining(s: "Subscription", profile: ProfileId) -> int:
    st = s.store.state(profile)
    if st is None or not st.end:
        return 0
    return max(0, int(seconds(s.clock.now(), local(s, st.end))))


# ── причина `expiry` ─────────────────────────────────────────────────────────

def expire(s: "Subscription", profile: ProfileId) -> list[Tell]:
    """Причина `expiry` — на профиль и все его устройства; держателям — доступ закрыт."""
    s.ports.blocks.profile_put(profile, "expiry", True)
    out: list[Tell] = []
    for d in s.ports.devices.of(profile):
        s.ports.blocks.device_put(d.device, "expiry", True)
        if d.holder is not None:
            out.append(Tell(to="holder", what="access_stopped", profile=profile, device=d.device))
    return out


def reactivate(s: "Subscription", profile: ProfileId) -> list[Tell]:
    """Снять `expiry` — именно её, не «разблокировать всё»: устройство, закрытое
    ещё и по трафику, остаётся закрытым, и держателю об этом не говорится."""
    s.ports.blocks.profile_put(profile, "expiry", False)
    out: list[Tell] = []
    for d in s.ports.devices.of(profile):
        s.ports.blocks.device_put(d.device, "expiry", False)
        if not d.traffic and d.holder is not None:
            out.append(Tell(to="holder", what="access_back", profile=profile, device=d.device))
    return out


# ── администратор ────────────────────────────────────────────────────────────

def start(s: "Subscription", profile: ProfileId, kind: Kind) -> Extended:
    conf = s.conf()
    if kind not in conf.kinds:
        raise failed(KIND)
    now = s.clock.now()
    end = None if kind == "never" else s.clock.shift(now, kind)
    credit = _credit.credit(conf, None, kind)            # первый оплаченный период
    end_m = s.clock.moment(end) if end is not None else None
    with s.store.tx():
        s.store.sub_start(profile, s.clock.moment(now), end_m, kind)
        if credit.after:
            s.store.balance_put(profile, credit.after)
    return Extended(end=end_m, credit=credit, tell=[])


def debt_days(st: "State") -> int:
    """Долг отсрочки в полных днях."""
    return int(st.grace_cut) // DAY_S


def kinds_for(conf: "Conf", st: "State") -> list[str]:
    """Какие виды периода продление даёт этой подписке сейчас — в порядке настроек.

    Подписке без срока — никакие: срок ей задаёт правка дат. Открытая приостановка
    администратора — не «без срока» (конец на её время пуст, настоящий сохранён), но и ей
    никакие: приостановку, поставленную без срока, сначала снимает администратор. Вид `never`
    продлением не дают никому: бессрочной подписку делает правка дат. Долг отсрочки
    вычитается из нового периода, поэтому вид годится, только если его наименьшая
    длина больше долга в полных днях, — иначе новый период ушёл бы в минус."""
    if not st.effective_end or st.open_admin:
        return []
    debt = debt_days(st)
    return [k for k in conf.kinds if k != "never" and KIND_MIN_DAYS.get(k, 0) > debt]


def extend_kinds(s: "Subscription", profile: ProfileId) -> list[str]:
    st = s.store.state(profile)
    if st is None:
        raise failed(NO_PROFILE)
    return kinds_for(s.conf(), st)


def extend(s: "Subscription", profile: ProfileId, kind: Kind, keep_remainder: bool) -> Extended:
    conf = s.conf()
    if kind not in conf.kinds:
        # слова отказа называют вид периода — как у создания профиля
        raise ApiError("failed", {"why": KIND, "kind": str(kind)})
    st = s.store.state(profile)
    if st is None or s.ports.profiles.facts(profile) is None:
        raise failed(NO_PROFILE)
    # Правило продления (`kinds_for`) — до любых изменений, и до выхода из приостановки
    # тоже: отказ ничего не трогает. Причина отказа называет, что именно не так.
    if not st.effective_end:
        raise failed(UNLIMITED)
    if st.open_admin:
        raise failed(OPEN_PAUSE)
    if kind == "never":
        raise failed(FOREVER)
    if kind not in kinds_for(conf, st):
        raise ApiError("failed", {"why": DEBT, "days": debt_days(st)})
    tell: list[Tell] = []
    # Идущая приостановка (любого вида) закрывается до продления: выход пересчитает
    # конец по факту и снимет `paused` с устройств. Без этого новый период снёс бы
    # строку приостановки, а причина `paused` осталась бы навечно.
    if st.paused:
        from awgbot.agent.subscription import _pause    # выход из приостановки зовёт эту часть сам
        left = _pause.leave(s, profile, auto=False)
        if left is not None:
            tell += left.tell
        st = s.store.state(profile) or st
    extra = remaining(s, profile) if keep_remainder else 0
    credit = _credit.credit(conf, st, kind)              # по состоянию до продления
    new_start = s.clock.now()
    # долг отсрочки вычитается из нового периода; вид длиннее долга (проверено выше) —
    # в минус не уходим
    new_end = s.clock.shift(new_start, kind, extra - st.grace_cut)
    s.ports.traffic.period_reset(profile)                # периодный трафик — заново, месячный — нет
    if st.status == "expired":
        tell += reactivate(s, profile)
    end_m = s.clock.moment(new_end)
    at = s.clock.moment()
    with s.store.tx():
        # аудит закрываемого периода; отсрочка и приостановка — права нового периода заново
        s.store.sub_archive(profile, "renewed", at)
        s.store.grace_archive(profile, "new_period", at)
        s.store.pause_archive(profile, "new_period", at)
        s.store.balance_put(profile, credit.after)       # счёт — заново
        s.store.sub_set(profile, {"period_start": s.clock.moment(new_start), "period_end": end_m,
                                  "period_kind": kind, "status": "active"})
        s.store.notified_put(profile, frozenset())        # новый период — пороги заново
    tell.append(Tell(to="owner", what="extended", profile=profile, end=end_m, credit=credit))
    return Extended(end=end_m, credit=credit, tell=tell)


def dates_put(s: "Subscription", profile: ProfileId, start: Moment, end: Moment | None) -> DatesSet:
    facts = s.ports.profiles.facts(profile)
    st = s.store.state(profile)
    if facts is None or facts.service or st is None:
        raise failed(NO_PROFILE)
    was_expired = st.status == "expired"
    now_expired = end is not None and seconds(local(s, end), s.clock.now()) >= 0
    status: Status = "expired" if now_expired else "active"
    with s.store.tx():
        if st.open_admin:
            # открытая приостановка: конец пуст, настоящий — сохранённый; его и правим
            # (запись в конец выход из приостановки затёр бы сохранённым)
            s.store.sub_set(profile, {"period_start": start, "status": status})
            s.store.saved_end_put(profile, end)
        else:
            s.store.sub_set(profile, {"period_start": start, "period_end": end, "status": status})
        s.store.notified_put(profile, frozenset())        # период сменился — пороги заново
    tell: list[Tell] = []
    if was_expired and not now_expired:
        tell += reactivate(s, profile)
        tell.append(Tell(to="owner", what="extended", profile=profile, end=end))
    elif not was_expired and now_expired:
        tell += expire(s, profile)
        tell.append(Tell(to="owner", what="expired", profile=profile))
    return DatesSet(start=start, end=end, status=status, tell=tell)


def days_plan(s: "Subscription", profiles: list[ProfileId], days: int) -> list[DaysPlan]:
    """Активной — конец + N; истёкшей — сегодня + N (от старого конца продление
    было бы пустым); открытой приостановке — сохранённый конец + N; бессрочной —
    ничего. Порядок — по имени профиля."""
    now = s.clock.now()
    delta = timedelta(days=int(days))
    found = []
    for pid in sorted({int(p) for p in profiles}):
        facts = s.ports.profiles.facts(pid)
        st = s.store.state(pid)
        if facts is None or facts.service or st is None:
            continue
        found.append((facts, st))
    found.sort(key=lambda fs: fs[0].name.lower())
    out: list[DaysPlan] = []
    for facts, st in found:
        end = st.effective_end
        if not end:
            out.append(DaysPlan(profile=facts.profile, old_end=None, new_end=None, from_now=False, unlimited=True))
            continue
        old = local(s, end)
        if st.status == "expired" or seconds(old, now) >= 0:
            out.append(DaysPlan(profile=facts.profile, old_end=s.clock.moment(old),
                                new_end=s.clock.moment(now + delta), from_now=True, unlimited=False))
        else:
            out.append(DaysPlan(profile=facts.profile, old_end=s.clock.moment(old),
                                new_end=s.clock.moment(old + delta), from_now=False, unlimited=False))
    return out


def days_add(s: "Subscription", profiles: list[ProfileId], days: int) -> DaysAdded:
    tell: list[Tell] = []
    with s.store.tx():
        plan = days_plan(s, profiles, days)
        for p in plan:
            if p.unlimited or p.new_end is None:
                continue
            st = s.store.state(p.profile)
            if st is None:
                continue
            if st.pause_mode == "admin_open" and st.pause_saved_end:
                s.store.saved_end_put(p.profile, p.new_end)
                continue
            got = dates_put(s, p.profile, Moment(st.start) if st.start else s.clock.moment(), p.new_end)
            # владельцу о продлении говорит объявление вызывающего — его слово здесь не нужно
            tell += [t for t in got.tell if t.to != "owner"]
    return DaysAdded(plan=plan, tell=tell)


# ── владелец ─────────────────────────────────────────────────────────────────

def grace_take(s: "Subscription", profile: ProfileId) -> Moment:
    """Долг фиксируется снимком в секундах — вычтется при следующем продлении."""
    days = s.conf().grace_days
    with s.store.tx():
        st = s.store.state(profile)
        if st is None:
            raise failed(NO_PROFILE)
        if st.status == "expired" or st.grace_used or st.kind != "year" or not st.end:
            raise failed(NO_OFFER)
        new_end = s.clock.moment(local(s, st.end) + timedelta(days=days))
        s.store.sub_set(profile, {"period_end": new_end})
        s.store.grace_put(profile, True, days * DAY_S)
    return new_end
