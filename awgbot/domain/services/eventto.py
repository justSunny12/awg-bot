"""eventto.py — адресаты и ссылки событий для мест выпуска прежнего слоя.

Событие говорит участнику (`To("user", pid)`, `To("holder", pid)`), а прежнее
уведомление — аккаунту Telegram профиля или держателя. Правило отбора то же: у
кого аккаунта Telegram нет, тому и прежде не писали — адресата нет и сейчас
(`None`); участник профиля — тот, чей это аккаунт. Ссылка на сущность — номер и
имя на момент события.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.access.model import ProfileId
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To


def ref(entity: Any) -> dict:
    """Поле-ссылка `{id, name}` профиля или устройства."""
    return {"id": int(entity.id), "name": str(entity.name or "")}


def participant(services: Any, profile: int | None) -> int:
    """Участник профиля; профиля нет или он ничей — 0."""
    if not profile:
        return 0
    try:
        who = services.agent.users.get(ProfileId(int(profile))).participant
    except ApiError as e:
        if e.name != "failed":                         # профиля уже нет — да; прочий отказ — наверх
            raise
        return 0
    return int(who or 0)


def user(services: Any, client: Any, role: str = "user") -> To | None:
    """Участник профиля в роли `role` — если у профиля есть аккаунт Telegram."""
    if client is None or not getattr(client, "tg_id", None):
        return None
    pid = participant(services, client.id)
    return To(role, pid) if pid > 0 else None


def holder(services: Any, dev: Any) -> To | None:
    """Держатель устройства — если у него есть аккаунт Telegram."""
    if dev is None or not getattr(dev, "friend_tg_id", None):
        return None
    pid = participant(services, getattr(dev, "holder_client_id", None))
    return To("holder", pid) if pid > 0 else None
