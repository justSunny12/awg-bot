"""_days.py — дни объявления: сдвиг конца периода набору профилей и однократность начисления.

Продление пишется до рассылки объявления, а рассылка идёт долго: перезапуск посреди неё оставляет
администратору «рассылаю» без отчёта, и он собирает объявление заново. Отметка «дни этого объявления
начислены» (`st_subscription.days_grant`) пишется той же транзакцией, что и продление: повтор того же
объявления (те же профили, те же дни) в пределах суток отвечает планом начисленного тогда, а дней не
добавляет. Конец рассылки (`days_close`) отметку снимает — следующее объявление с теми же днями тем же
людям уже новое продление. Сутки — потолок на случай, когда оборванную рассылку так и не повторили:
давняя отметка не должна съесть настоящее продление.
"""
from __future__ import annotations

import json
from datetime import timedelta
from typing import Final, Sequence

from awgbot.agent.access.model import ProfileId
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription._period import dates_put, time
from awgbot.agent.subscription._time import seconds
from awgbot.agent.subscription.model import DaysAdded, DaysPlan
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

FRESH: Final = timedelta(days=1)


def plan(ctx: Ctx, profiles: Sequence[ProfileId], days: int) -> list[DaysPlan]:
    """Живой — конец + N; истёкшей — сегодня + N (от старого конца продление было бы пустым); открытой
    приостановке — сохранённый конец + N; бессрочной — ничего. Порядок — по имени профиля."""
    t = time(ctx)
    now = t.now()
    delta = timedelta(days=int(days))
    found: list[tuple[str, ProfileId]] = []
    for pid in sorted({int(p) for p in profiles}):
        try:
            prof = ctx.users.get(pid)
        except ApiError:
            continue                                     # нет профиля — номер пропускается
        if prof.service:
            continue
        found.append((str(prof.name).lower(), pid))
    found.sort(key=lambda x: x[0])
    out: list[DaysPlan] = []
    for _name, pid in found:
        st = ctx.store.state(pid)
        end = st.effective_end if st is not None else None
        if st is None or not end:
            out.append(DaysPlan(profile=pid, old_end=None, new_end=None, from_now=False, unlimited=True))
            continue
        old = t.local(end)
        if st.status == "expired" or seconds(old, now) >= 0:
            out.append(DaysPlan(profile=pid, old_end=Moment(t.moment(old)), new_end=Moment(t.moment(now + delta)),
                                from_now=True, unlimited=False))
        else:
            out.append(DaysPlan(profile=pid, old_end=Moment(t.moment(old)), new_end=Moment(t.moment(old + delta)),
                                from_now=False, unlimited=False))
    return out


def _mark(ctx: Ctx, profiles: Sequence[ProfileId], days: int, got: Sequence[DaysPlan]) -> str:
    return json.dumps({"targets": sorted(int(p) for p in profiles), "days": int(days), "at": time(ctx).moment(),
                       "plan": {str(int(e.profile)): [e.old_end, e.new_end, bool(e.from_now)] for e in got}})


def _given(ctx: Ctx, profiles: Sequence[ProfileId], days: int) -> dict[str, list[object]] | None:
    """План начисленного продления того же объявления; нет такой отметки — `None`."""
    try:
        mark = json.loads(ctx.store.grant() or "null")
        if not isinstance(mark, dict):
            return None
        if mark.get("targets") != sorted(int(p) for p in profiles) or mark.get("days") != int(days):
            return None
        t = time(ctx)
        age = t.now() - t.local(str(mark.get("at") or ""))
        got = mark.get("plan")
    except (ValueError, TypeError):
        return None
    if not timedelta(0) <= age < FRESH or not isinstance(got, dict):
        return None
    if not all(isinstance(e, list) and len(e) == 3 for e in got.values()):
        return None
    return got


def _restore(ctx: Ctx, profiles: Sequence[ProfileId], days: int, given: dict[str, list[object]]) -> list[DaysPlan]:
    """План того продления: нынешние профили, даты — начисленные тогда; профиля, которого в отметке нет,
    в плане нет."""
    out: list[DaysPlan] = []
    for e in plan(ctx, profiles, days):
        got = given.get(str(int(e.profile)))
        if got is None:
            continue
        old, new, from_now = got
        out.append(DaysPlan(profile=e.profile, old_end=Moment(str(old)) if old else None,
                            new_end=Moment(str(new)) if new else None, from_now=bool(from_now),
                            unlimited=e.unlimited))
    return out


def add(ctx: Ctx, profiles: Sequence[ProfileId], days: int) -> DaysAdded:
    with ctx.store.tx(immediate=True):
        given = _given(ctx, profiles, days)
        if given is not None:
            return DaysAdded(plan=_restore(ctx, profiles, days, given), repeated=True)
        got = plan(ctx, profiles, days)
        for p in got:
            if p.unlimited or p.new_end is None:
                continue
            st = ctx.store.state(p.profile)
            if st is None:
                continue
            if st.pause_mode == "admin_open" and st.pause_saved_end:
                ctx.store.saved_end_put(p.profile, p.new_end)
                continue
            # владельцу о продлении говорит само объявление; держателям — о вернувшемся доступе
            dates_put(ctx, p.profile, Moment(st.start) if st.start else Moment(time(ctx).moment()), p.new_end,
                      notify=False, owner_words=False)
        ctx.store.grant_put(_mark(ctx, profiles, days, got))
    return DaysAdded(plan=got, repeated=False)


def close(ctx: Ctx) -> None:
    """Рассылка дошла до конца: следующее такое же объявление — новое продление."""
    if ctx.store.grant():
        with ctx.store.tx():
            ctx.store.grant_put("")


__all__ = ["FRESH", "add", "close", "plan"]
