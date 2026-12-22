"""_pause.py — приостановка подписки: вход владельца и администратора, выход (руками, по сроку, по коду
из письма), такт приостановок.

Строка приостановки и причина `paused` пишутся под одним замком записи с первой строки: продление или
вторая приостановка из другого потока ждут, а не затираются прочитанным раньше. Причина `paused` ложится
на профиль и все его устройства и снимается так же; эпизода блокировки она не открывает и не закрывает
(у приостановки своя история).
"""
from __future__ import annotations

import secrets
from datetime import timedelta
from functools import partial
from typing import Callable, Final, Literal

from awgbot.agent.access.model import ProfileId
from awgbot.agent.subscription import _credit, _say
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription._period import failed, must, time
from awgbot.agent.subscription._time import DAY_S, ceil_days, seconds
from awgbot.agent.subscription.model import ADMIN_PAUSE, CODE_LEN, NO_PAUSE, NOT_PAUSED, Paused, Resumed
from awgbot.agent.subscription.store import State
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

How = Literal["auto", "email_code", "by_admin", "by_owner"]

# Безопасный алфавит: без 0/O, 1/l/I — код нельзя перепутать при ручном наборе с телефона.
_ALPHABET: Final = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz"


def code(ctx: Ctx) -> str:
    """Одноразовый код выхода из приостановки письмом."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(int(ctx.conf.get(CODE_LEN))))


def _paused_reason(ctx: Ctx, profile: ProfileId) -> bool:
    return "paused" in ctx.blocks.profile_reasons(profile)


def can_pause(ctx: Ctx, profile: ProfileId, st: State | None, expired: bool,
              paused_reason: Callable[[ProfileId], bool] | None = None) -> bool:
    """Владелец может приостановить сейчас: профиль не служебный, приостановка не идёт, причины
    `paused` на профиле нет, подписка не истекла, на счёте есть дни и у срока есть конец. `st` — строка
    срока, уже прочитанная вызывающим; `paused_reason` — проверка причины, которую список считает одним
    чтением на все профили (иначе — чтение причин этого профиля)."""
    if st is None or st.paused or expired or _credit.available(st) <= 0:
        return False
    if profile == ctx.users.service():
        return False
    return not (paused_reason or partial(_paused_reason, ctx))(profile)


def enter(ctx: Ctx, profile: ProfileId, days: int | None) -> Paused:
    """Приостановка владельца: `days` со счёта (`None` — весь счёт, больше счёта — сколько есть), конец
    сдвигается вперёд на них."""
    t = time(ctx)
    with ctx.store.tx(immediate=True):
        st = must(ctx, profile)
        if st is None or st.paused or ctx.users.get(profile).service or _paused_reason(ctx, profile):
            raise failed(NO_PAUSE)
        now = t.now()
        expired = st.status == "expired" or (st.end is not None and seconds(t.local(st.end), now) >= 0)
        avail = _credit.available(st)
        reserved = avail if days is None else max(0, min(int(days), avail))
        if expired or reserved <= 0 or not st.end:
            raise failed(NO_PAUSE)
        # кода выхода письмом вход не заводит: показать его можно только один раз, а повтор заведения тем
        # же ключом должен вернуть ответ целиком — код выпускает отдельное действие
        # (`subscription.resume_code`)
        since = t.moment(now)
        ctx.store.pause_put(profile, since=since, reserved=reserved, used=st.pause_used,
                            balance=st.pause_balance - reserved, mode="user")
        ctx.store.sub_set(profile, {"period_end": t.days(st.end, reserved)})
        _say.reason(ctx, profile, "paused", True)
        for d, to in _say.holders(ctx, profile):
            ctx.events.emit(ev.evt_subscription_paused, "", {"profile": _say.ref(ctx, profile),
                                                             "device": _say.device_ref(d)}, to=[to])
    return Paused(reserved_days=reserved, until=Moment(t.moment(now + timedelta(days=reserved))))


def issue_code(ctx: Ctx, profile: ProfileId) -> str:
    """Код выхода письмом идущей приостановке владельца; прежний гаснет. Эпизод и счёт не трогаются:
    пишется только код."""
    with ctx.store.tx(immediate=True):
        st = must(ctx, profile)
        if st is None or not st.paused or (st.pause_mode or "user") != "user":
            raise failed(NOT_PAUSED)
        fresh = code(ctx)
        ctx.store.code_put(profile, fresh)
    return fresh


def enter_admin(ctx: Ctx, profile: ProfileId, days: int) -> int:
    """Срочная (`days` > 0): конец вперёд на `days`, выход по сроку. Открытая (`0`): конец пуст на её
    время, настоящий сохраняется для пересчёта. Без потолка счёта и без привязки к виду периода; никому
    не говорит."""
    t = time(ctx)
    with ctx.store.tx(immediate=True):
        st = ctx.store.state(profile)
        if st is None or st.paused or profile == ctx.users.service():
            return 0
        now = t.moment()
        if days > 0:
            ctx.store.pause_put(profile, since=now, reserved=days, used=st.pause_used, balance=st.pause_balance,
                                mode="admin_fixed")
            if st.end:
                ctx.store.sub_set(profile, {"period_end": t.days(st.end, days)})
        else:
            ctx.store.pause_put(profile, since=now, reserved=0, used=st.pause_used, balance=st.pause_balance,
                                mode="admin_open", saved_end=st.end)
            ctx.store.sub_set(profile, {"period_end": None})
        _say.reason(ctx, profile, "paused", True)
    return days


def leave(ctx: Ctx, profile: ProfileId, *, auto: bool, owner_only: bool = False) -> Resumed | None:
    """Выход из идущей приостановки любого вида; `auto` — по сроку. Конец пересчитывается по фактической
    длительности; `owner_only` — снимает владелец: приостановку администратора он не снимает, а скрытой от него
    (`blocks.pause_shown`) для него нет — отказ с её именем выдал бы молчащую блокировку. Слов нет: их говорит
    вызывающий (`said`)."""
    t = time(ctx)
    with ctx.store.tx(immediate=True):
        st = ctx.store.state(profile)
        if st is None or not st.pause_since:
            return None
        mode = st.pause_mode or "user"
        if owner_only and mode != "user":
            if not ctx.blocks.pause_shown(profile):
                return None
            raise ApiError("denied", {"why": ADMIN_PAUSE})
        now = t.now()
        since = t.local(st.pause_since)
        actual = ceil_days(seconds(since, now))
        end: str | None
        if mode == "admin_open":
            # конец был пуст на время приостановки: сохранённый плюс фактические дни
            end = t.days(st.pause_saved_end, actual) if st.pause_saved_end else None
            used_add = 0
        else:
            # срок сдвигали вперёд на резерв — неиспользованное откатывается
            actual = max(0, min(actual, st.pause_reserved))
            end = t.days(st.end, -(st.pause_reserved - actual)) if st.end else None
            used_add = 0
            if mode == "user":
                # счёт расходует только приостановка владельца; израсходованное этим периодом — от
                # позднего из начала приостановки и начала периода (продление на приостановке начало
                # новый период посреди неё)
                frm = max(since, t.local(st.start)) if st.start else since
                used_add = max(0, min(ceil_days(seconds(frm, now)), actual))
        balance = st.pause_balance
        if mode == "user":
            balance += st.pause_reserved - actual        # неиспользованное — обратно на счёт
        ctx.store.pause_snapshot(profile, "auto" if auto else "manual", t.moment(now))
        # эпизод гаснет, израсходованное за период остаётся до нового периода
        ctx.store.pause_put(profile, since=None, reserved=0, used=st.pause_used + used_add, balance=max(0, balance),
                            mode=None)
        ctx.store.sub_set(profile, {"period_end": end})
        _say.reason(ctx, profile, "paused", False)
        _say.withdraw(ctx, profile, paused=True)     # «приостановлено» держателю уже не правда
    return Resumed(profile=profile, days=actual, end=Moment(end) if end else None)


def said(ctx: Ctx, got: Resumed, how: How) -> None:
    """Держателям, чьё устройство открыто совсем, — «доступ снова активен» вариантом способа снятия."""
    at = time(ctx).moment()
    for d, to in _say.holders(ctx, got.profile):
        if _say.open_completely(ctx, d):
            ctx.events.emit(ev.evt_subscription_resumed, how, {"profile": _say.ref(ctx, got.profile),
                                                               "device": _say.device_ref(d), "at": at},
                            to=[to], actions=[])


def resume(ctx: Ctx, profile: ProfileId, notify: bool, owner_only: bool) -> Resumed:
    """Снимает человек: владелец — только свою; администратор и модули агента — любую."""
    with ctx.store.tx(immediate=True):
        must(ctx, profile)
        got = leave(ctx, profile, auto=False, owner_only=owner_only)
        if got is None:
            raise failed("not_paused")
        said(ctx, got, "by_owner" if owner_only else "by_admin")
        if not owner_only and notify:
            to = _say.owner(ctx, profile)
            if to is not None:
                fields: dict[str, object] = {"profile": _say.ref(ctx, profile), "at": time(ctx).moment()}
                if got.end:
                    fields["end"] = str(got.end)
                ctx.events.emit(ev.evt_subscription_resumed, "by_admin", fields, to=[to])
    return got


def resume_admin(ctx: Ctx, profile: ProfileId) -> Resumed | None:
    """Приостановку администратора — срочную или открытую — закрыть, если она идёт."""
    with ctx.store.tx(immediate=True):
        st = ctx.store.state(profile)
        if st is None or not st.paused or (st.pause_mode or "user") == "user":
            return None
        got = leave(ctx, profile, auto=False)
        if got is not None:
            said(ctx, got, "by_admin")
    return got


def by_code(ctx: Ctx, raw: str) -> Resumed | None:
    """Код одноразовый: выход гасит его вместе с эпизодом, второе письмо с ним уже ничего не найдёт."""
    with ctx.store.tx(immediate=True):
        pid = ctx.store.by_code((raw or "").strip())
        if pid is None:
            return None
        st = ctx.store.state(pid)
        if st is None or not st.paused or st.pause_mode != "user":
            return None
        got = leave(ctx, pid, auto=False)
        if got is None:
            return None
        said(ctx, got, "email_code")
        to = _say.to(ctx, pid, "user")
        if to is not None:
            ctx.events.emit(ev.evt_subscription_resumed, "email_code",
                            {"profile": _say.ref(ctx, pid), "at": time(ctx).moment(), "days": int(got.days)},
                            to=[to], actions=[])
    return got


def tick(ctx: Ctx) -> None:
    """Срочные приостановки, чей резерв вышел, снимаются по сроку; открытую снимает только
    администратор."""
    t = time(ctx)
    now = t.now()
    states = ctx.store.states()
    for prof in ctx.users.owners():
        st = states.get(int(prof.id))
        if st is None or not st.pause_since or (st.pause_mode or "user") == "admin_open":
            continue
        if seconds(t.local(st.pause_since), now) < st.pause_reserved * DAY_S:
            continue
        with ctx.store.tx(immediate=True):
            got = leave(ctx, prof.id, auto=True)
            if got is None:
                continue
            said(ctx, got, "auto")
            if st.pause_mode in (None, "user"):
                to = _say.to(ctx, prof.id, "user")
                if to is not None:
                    fields: dict[str, object] = {"profile": _say.ref(ctx, prof.id), "at": t.moment(),
                                                 "days": int(got.days)}
                    if got.end is not None:
                        fields["end"] = str(got.end)
                    # без «💳 Подписка»: кнопку несёт только «снята администратором»
                    ctx.events.emit(ev.evt_subscription_resumed, "auto", fields, to=[to], actions=[])


__all__ = ["How", "can_pause", "code", "enter", "enter_admin", "issue_code", "leave", "resume", "resume_admin", "said",
           "tick"]
