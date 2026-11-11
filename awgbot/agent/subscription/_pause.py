"""_pause.py — приостановка подписки: вход владельца и администратора, выход
(руками, по сроку, по коду из письма), такт приостановок.

Строка приостановки и причина `paused` на профиле пишутся под одним замком
записи с первой строки: продление или вторая приостановка из другого потока
ждут, а не затираются прочитанным раньше. Причину на профиле ставит бит в
базе, а не маска из прочитанного: чужая причина, поставленная после чтения,
цела. Причины на устройствах ложатся после записи — каскадом.
"""
from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from awgbot.agent.access.model import ProfileId
from awgbot.agent.subscription import _credit
from awgbot.agent.subscription._period import DAY_S, ceil_days, failed, local, seconds
from awgbot.agent.subscription.model import ADMIN_PAUSE, NO_PAUSE, NO_PROFILE, NOT_PAUSED, Paused, Resumed, Tell
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.subscription.ops import Subscription


def enter(s: "Subscription", profile: ProfileId, days: int | None) -> Paused:
    """Приостановка владельца: `days` со счёта (`None` — весь счёт, больше
    счёта — сколько есть), конец сдвигается вперёд на них."""
    with s.store.tx(immediate=True):
        facts = s.ports.profiles.facts(profile)
        st = s.store.state(profile)
        if facts is None or st is None:
            raise failed(NO_PROFILE)
        if facts.service or st.paused or facts.paused:
            raise failed(NO_PAUSE)
        avail = _credit.available(st)
        reserved = avail if days is None else max(0, min(int(days), avail))
        if reserved <= 0 or not st.end:
            raise failed(NO_PAUSE)
        now = s.clock.now()
        # код выхода письмом — при каждом входе, даже если выход письмом выключен:
        # код безвреден, а включат выход позже — сработает
        code = s.ports.codes.new()
        s.store.pause_put(profile, since=s.clock.moment(now), reserved=reserved, used=st.pause_used,
                          balance=st.pause_balance - reserved, mode="user", code=code)
        s.store.sub_set(profile, {"period_end": s.clock.moment(local(s, st.end) + timedelta(days=reserved))})
        s.ports.blocks.profile_mark(profile, "paused", True)
    tell: list[Tell] = []
    for d in s.ports.devices.of(profile):
        s.ports.blocks.device_put(d.device, "paused", True)
        if d.holder is not None:
            tell.append(Tell(to="holder", what="pause_started", profile=profile, device=d.device))
    return Paused(reserved_days=reserved, code=code, tell=tell)


def enter_admin(s: "Subscription", profile: ProfileId, days: int) -> int:
    """Срочная (`days` > 0): конец вперёд на `days`, выход по сроку. Открытая
    (`0`): конец пуст на её время, настоящий сохраняется для пересчёта. Без
    потолка счёта и без привязки к виду периода; причину не ставит и никому не
    говорит — это дело модуля блокировок."""
    with s.store.tx(immediate=True):
        facts = s.ports.profiles.facts(profile)
        st = s.store.state(profile)
        if facts is None or facts.service or st is None or st.paused:
            return 0
        now = s.clock.moment()
        if days > 0:
            s.store.pause_put(profile, since=now, reserved=days, used=st.pause_used, balance=st.pause_balance,
                              mode="admin_fixed")
            if st.end:
                s.store.sub_set(profile, {"period_end": s.clock.moment(local(s, st.end) + timedelta(days=days))})
        else:
            s.store.pause_put(profile, since=now, reserved=0, used=st.pause_used, balance=st.pause_balance,
                              mode="admin_open", saved_end=st.end)
            s.store.sub_set(profile, {"period_end": None})
    return days


def leave(s: "Subscription", profile: ProfileId, *, auto: bool, owner_only: bool = False) -> Resumed | None:
    """Выход из идущей приостановки любого вида; `auto` — по сроку. Конец
    пересчитывается по фактической длительности; `owner_only` — снимает
    владелец: приостановку администратора он не снимает."""
    with s.store.tx(immediate=True):
        st = s.store.state(profile)
        if st is None or not st.pause_since:
            return None
        mode = st.pause_mode or "user"
        if owner_only and mode != "user":
            raise ApiError("denied", {"why": ADMIN_PAUSE})
        now = s.clock.now()
        actual = ceil_days(seconds(s.clock.parse(st.pause_since), now))
        end: Moment | None
        if mode == "admin_open":
            # конец был пуст на время приостановки: сохранённый плюс фактические дни
            end = (s.clock.moment(local(s, st.pause_saved_end) + timedelta(days=actual))
                   if st.pause_saved_end else None)
            used_add = 0
        else:
            # срок сдвигали вперёд на резерв — неиспользованное откатывается
            actual = max(0, min(actual, st.pause_reserved))
            end = Moment(st.end) if st.end else None
            if st.end:
                end = s.clock.moment(local(s, st.end) - timedelta(days=st.pause_reserved - actual))
            used_add = actual if mode == "user" else 0   # счёт расходует только приостановка владельца
        balance = st.pause_balance
        if mode == "user":
            balance += st.pause_reserved - actual        # неиспользованное — обратно на счёт
        s.store.pause_snapshot(profile, "auto" if auto else "manual", s.clock.moment(now))
        # эпизод гаснет, израсходованное за период остаётся до нового периода
        s.store.pause_put(profile, since=None, reserved=0, used=st.pause_used + used_add, balance=max(0, balance),
                          mode=None)
        s.store.sub_set(profile, {"period_end": end})
        s.ports.blocks.profile_mark(profile, "paused", False)
    tell: list[Tell] = []
    for d in s.ports.devices.of(profile):
        s.ports.blocks.device_put(d.device, "paused", False)
        # «доступ вернулся» — только если устройство открыто совсем: у него могут
        # остаться другие причины (администратор, трафик); об их снятии скажет их поток
        if d.holder is not None:
            fresh = s.ports.devices.get(d.device)
            if fresh is not None and not fresh.blocked:
                tell.append(Tell(to="holder", what="pause_ended", profile=profile, device=d.device))
    if auto and mode == "user":
        tell.append(Tell(to="owner", what="pause_auto_ended", profile=profile, days=actual, end=end))
    return Resumed(profile=profile, days=actual, end=end, tell=tell)


def resume(s: "Subscription", profile: ProfileId) -> Resumed:
    """Снимает человек: владелец — только свою; вызов из своего процесса (актора
    нет) и администратор — любую."""
    owner_only = s.actor() is not None and "admin" not in set(s.who())
    got = leave(s, profile, auto=False, owner_only=owner_only)
    if got is None:
        raise failed(NOT_PAUSED)
    return got


def by_code(s: "Subscription", code: str) -> Resumed | None:
    """Код одноразовый: выход гасит его вместе с эпизодом, второе письмо с ним
    уже ничего не найдёт."""
    pid = s.store.by_code((code or "").strip())
    if pid is None:
        return None
    st = s.store.state(pid)
    if st is None or not st.paused or st.pause_mode != "user":
        return None
    got = leave(s, pid, auto=False)
    if got is None:
        return None
    return Resumed(profile=pid, days=got.days, end=got.end,
                   tell=[*got.tell, Tell(to="owner", what="pause_ended_by_code", profile=pid, days=got.days)])


def tick(s: "Subscription") -> list[Resumed]:
    """Срочные приостановки, чей резерв вышел, снимаются по сроку; открытую
    снимает только администратор."""
    now = s.clock.now()
    states = s.store.states()
    out: list[Resumed] = []
    for facts in s.ports.profiles.owners():
        st = states.get(facts.profile)
        if st is None or not st.pause_since or (st.pause_mode or "user") == "admin_open":
            continue
        if seconds(s.clock.parse(st.pause_since), now) >= st.pause_reserved * DAY_S:
            got = leave(s, facts.profile, auto=True)
            if got is not None:
                out.append(got)
    return out
