"""profile.py — профиль человека в чате глазами текстов: прежние имена полей над ответами агента.

Тексты экранов пользователя читают поля профиля по прежним именам
(`period_end`, `traffic_limit`, `pause_mode`, `is_paused` …). Вид собирается из
трёх чтений одной пачки — профиль, подписка, трафик месяца — и отдаёт те же
значения под теми же именами, поэтому текст, переведённый на вид, печатает
прежние байты. Аккаунта Telegram в виде нет: адрес человека — актор в ответе
«кто я».

Чего ответы агента не несут, вид не выдумывает: приостановка видна, только пока
она идёт (вне её — пустые поля и нули), отметки «уже сказано» — забота агента.
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.blocks.model import mask_of
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users.model import Profile


@dataclass(frozen=True)
class ProfileView:
    """Профиль, его срок и пределы — полями с прежними именами (см. шапку)."""
    id: int
    name: str
    kind: str                            # owner — свой профиль; guest — профиль держателя переданных устройств
    device_limit: int
    block_reason: int                    # маска причин блокировки, как в базе
    is_service: int
    activation_status: str
    created_at: str
    routing_allowed: int
    period_start: str | None
    period_end: str | None
    period_kind: str | None
    status: str
    traffic_limit: int
    bonus_bytes: int
    bonus_granted_month: int
    grace_used: int
    grace_pending_cut: int
    pause_active_since: str | None
    pause_reserved_days: int
    pause_used_days: int
    pause_balance_days: int
    pause_mode: str | None
    pause_saved_end: str | None

    @property
    def is_guest(self) -> bool:
        return self.kind == "guest"

    @property
    def is_paused(self) -> bool:
        return self.pause_active_since is not None

    @property
    def effective_period_end(self) -> str | None:
        """Конец периода «по-настоящему»: на открытой приостановке администратора конец
        пуст (временно бессрочно), настоящий — сохранённый."""
        if self.pause_mode == "admin_open" and self.pause_saved_end:
            return self.pause_saved_end
        return self.period_end


def view(profile: Profile, sub: Sub, usage: Usage) -> ProfileView:
    """Вид профиля из ответов `users.get`, `subscription.get`, `traffic.month` одного профиля."""
    pause = sub.pause
    return ProfileView(
        id=int(profile.id), name=profile.name, kind=profile.kind, device_limit=int(profile.device_limit),
        block_reason=mask_of(list(profile.blocked)), is_service=int(profile.service),
        activation_status=profile.state, created_at=str(profile.created_at), routing_allowed=int(profile.routing),
        period_start=sub.start, period_end=sub.end, period_kind=sub.kind, status=sub.status,
        traffic_limit=int(usage.limit), bonus_bytes=int(usage.bonus), bonus_granted_month=int(usage.bonus_granted),
        grace_used=int(sub.grace_used), grace_pending_cut=int(sub.grace_debt_s),
        pause_active_since=pause.since if pause is not None else None,
        pause_reserved_days=int(pause.reserved_days) if pause is not None else 0,
        pause_used_days=int(sub.pause_used), pause_balance_days=int(sub.pause_balance),
        pause_mode=pause.mode if pause is not None else None,
        pause_saved_end=pause.saved_end if pause is not None else None)


__all__ = ["ProfileView", "view"]
