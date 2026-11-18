"""_block.py — ручная блокировка профиля с приостановкой подписки и её снятие.

Блокировка — одна транзакция: ручная причина профиля (модуль блокировок разносит её по устройствам и
говорит владельцу и держателям), затем приостановка администратора (её причина `paused` ложится на
профиль и устройства модулем подписок; о ней отдельно не говорится). Снятие — только стоящие на профиле
причины; приостановка администратора закрывается один раз и до первой причины — держателям о ней слова
модуля подписок, слово о снятой блокировке их от снятия приостановки не отличает. Отказ посередине
возвращает всё; доступ адресов в ядре меняется после коммита.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import ProfileId
from awgbot.agent.blocks.model import Blocked, ManualProfile, ManualProfiles
from awgbot.agent.people._ctx import Ctx

# ручные причины профиля — в порядке снятия: скрытая первой
_MANUAL: Final[tuple[ManualProfile, ...]] = ("admin_silent", "admin_notified")


def block(ctx: Ctx, profile: ProfileId, reason: ManualProfile, pause: int | None) -> Blocked:
    with ctx.tx():
        before = ctx.blocks.profile(profile).reasons    # нет профиля — его отказ `no_profile`
        ctx.blocks.profile_block(profile, reason)       # администратор и служебный — его отказ `admin_profile`
        if pause is not None:
            ctx.subscription.pause_admin(profile, pause)
        after = ctx.blocks.profile(profile).reasons
    return Blocked(reasons=list(after), changed=set(after) != set(before))


def unblock(ctx: Ctx, profile: ProfileId, reasons: ManualProfiles) -> Blocked:
    with ctx.tx():
        before = ctx.blocks.profile(profile).reasons
        # только то, что на профиле стоит: снятие причины, которой нет, не закрывает приостановку и не
        # говорит «разблокировано» тем, кого не блокировали
        todo = [r for r in _MANUAL if r in reasons and r in before]
        if not todo:
            return Blocked(reasons=list(before), changed=False)
        ctx.subscription.resume_admin(profile)
        ctx.blocks.profile_unblock(profile, todo)
        after = ctx.blocks.profile(profile).reasons
    return Blocked(reasons=list(after), changed=set(after) != set(before))


__all__ = ["block", "unblock"]
