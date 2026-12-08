"""_days.py — дни объявления: сдвиг конца периода набору профилей.

Повтор того же вызова (перезапуск посреди рассылки, повтор после обрыва связи) не начисляет дни второй
раз ключом идемпотентности вызова: диспетчер отдаёт исход, записанный под ключом, а не исполняет
продление заново. Своей отметки «уже начислено» модуль не держит: новый вызов — новое начисление, в том
числе такое же объявление тем же людям в те же сутки.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Sequence

from awgbot.agent.access.model import ProfileId
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription._period import dates_put, time
from awgbot.agent.subscription._time import seconds
from awgbot.agent.subscription.model import DaysAdded, DaysPlan
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment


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


def add(ctx: Ctx, profiles: Sequence[ProfileId], days: int) -> DaysAdded:
    """Каждому — правкой дат (`dates_put`): она же правит сохранённый конец открытой приостановки
    администратора и сверяет статус с причиной `expiry` — истёкшему под такой приостановкой дни
    возвращают доступ, как и прочим."""
    with ctx.store.tx(immediate=True):
        got = plan(ctx, profiles, days)
        for p in got:
            if p.unlimited or p.new_end is None:
                continue
            st = ctx.store.state(p.profile)
            if st is None:
                continue
            # владельцу о продлении говорит само объявление; держателям — о вернувшемся доступе
            dates_put(ctx, p.profile, Moment(st.start) if st.start else Moment(time(ctx).moment()), p.new_end,
                      notify=False, owner_words=False)
    return DaysAdded(plan=got)


__all__ = ["add", "plan"]
