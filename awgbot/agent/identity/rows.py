"""rows.py — строки хранилища в типах договора и общие отказы частей модуля."""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.identity.model import (BINDINGS_FULL, BOUND_ELSEWHERE, CHAT, TELEGRAM_MAX, Binding, Participant,
                                         Provider, Role)
from awgbot.agent.identity.store import Row, Store
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

# строка базы — в слово договора: поставщика или роли, которых договор не знает,
# наружу не отдать (провод их не пропустит), их запись пропускается
PROVIDERS: Final[Mapping[str, Provider]] = {"telegram": "telegram", "cli": "cli"}
ROLES: Final[Mapping[str, Role]] = {"admin": "admin", "peer_admin": "peer_admin"}


def _moment(value: object) -> Moment | None:
    return None if value is None else Moment(str(value))


def binding(row: Row) -> Binding | None:
    provider = PROVIDERS.get(str(row["provider"]))
    if provider is None:
        return None
    seen_by = row["seen_by"]
    return Binding(provider=provider, subject=str(row["subject"]), label=str(row["label"]),
                   handle=str(row["handle"]), seen_at=_moment(row["seen_at"]),
                   seen_by=str(seen_by) if seen_by else None, created_at=Moment(str(row["created_at"])))


def bindings(store: Store, pid: int) -> list[Binding]:
    return [b for b in (binding(r) for r in store.bindings(pid)) if b is not None]


def participant(store: Store, pid: int | None) -> Participant | None:
    """Участник целиком; `None` — такого нет (или номер не назван). Основная привязка чата — первая
    по времени появления среди привязок поставщиков чата."""
    if pid is None:
        return None
    row = store.participant(pid)
    if row is None:
        return None
    roles = [r for r in (ROLES.get(x) for x in store.roles(pid)) if r is not None]
    found = bindings(store, pid)
    chat = next((b for b in found if b.provider in CHAT), None)
    return Participant(id=int(row["id"]), name=str(row["name"]), roles=roles, bindings=found, chat=chat)


def must(store: Store, pid: int) -> Participant:
    """Участник, заведённый или найденный в этой же транзакции."""
    found = participant(store, pid)
    if found is None:
        raise RuntimeError(f"участник {pid} пропал внутри своей транзакции")
    return found


def failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


def bound_elsewhere(pid: int) -> ApiError:
    """Привязка у другого участника: перенос оставил бы его профиль без владельца."""
    return ApiError("failed", {"why": BOUND_ELSEWHERE, "participant": pid})


def full() -> ApiError:
    """Привязок Telegram у участника больше нельзя: данные — предел."""
    return ApiError("failed", {"why": BINDINGS_FULL, "limit": TELEGRAM_MAX})
