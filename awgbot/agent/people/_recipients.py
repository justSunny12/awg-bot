"""_recipients.py — кому слово объявления администратора по набору профилей: участники-владельцы и
участники-держатели их устройств — каждый один раз, по возрастанию номера, с привязками. Служебный
профиль и профиль без участника пропускает модуль профилей."""
from __future__ import annotations

from typing import Sequence

from awgbot.agent.access.model import ProfileId
from awgbot.agent.people._ctx import Ctx
from awgbot.agent.people.model import Recipient


def recipients(ctx: Ctx, profiles: Sequence[ProfileId], owners_only: bool) -> list[Recipient]:
    wanted = sorted({int(p) for p in profiles})
    out: dict[int, Recipient] = {}
    for r in ctx.users.recipients(wanted):
        out[int(r.participant)] = Recipient(participant=r.participant, owns=list(r.profiles), holds=False,
                                            bindings=list(r.bindings))
    if not owners_only:
        holders: list[int] = []
        for p in wanted:
            for lent in ctx.devices.lent(p):
                if int(lent.holder.profile) not in holders:
                    holders.append(int(lent.holder.profile))
        if holders:
            for r in ctx.users.recipients(sorted(holders)):
                had = out.get(int(r.participant))
                if had is None:
                    out[int(r.participant)] = Recipient(participant=r.participant, owns=[], holds=True,
                                                        bindings=list(r.bindings))
                else:
                    out[int(r.participant)] = Recipient(participant=had.participant, owns=had.owns, holds=True,
                                                        bindings=had.bindings)
    return [out[k] for k in sorted(out)]


__all__ = ["recipients"]
