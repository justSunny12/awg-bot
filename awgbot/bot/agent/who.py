"""who.py — кто пишет боту: ответ агента «кто я» и вид своего профиля.

Роль человека в чате решает агент: `access.whoami` называет участника актора
события, его роли, свой профиль и профиль-держатель. Свой профиль бот читает
одной пачкой — профиль, подписка, трафик месяца — и отдаёт текстам видом с
прежними именами полей (`bot/screens/profile.py`).

Вид собирается у своего профиля, а у держателя (у кого лишь переданные
устройства) — у его профиля-держателя: его агент держателю читать даёт.
Отказ одного из чтений пачки — вида нет, отказ не скрывается: строка в журнал.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from awgbot.agent.access.model import Who
from awgbot.bot.screens.profile import ProfileView, view
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.bot")


@dataclass(frozen=True)
class Seen:
    """Что бот узнал о человеке на входе: ответ «кто я» и вид своего профиля (`None` — нет)."""
    who: Who
    profile: ProfileView | None = None


async def whoami(agent: Any) -> Who:
    """Ответ агента «кто я» для актора текущей области событий."""
    got: Who = await agent.access.whoami()
    return got


async def own_profile(agent: Any, who: Who) -> ProfileView | None:
    """Вид своего профиля актора (у держателя — профиля-держателя) одной пачкой чтений; профиля
    нет (или сборка без профилей, как у шлюза) — `None`."""
    pid = who.profile if who.profile is not None else who.holder
    if pid is None or "users" not in agent.modules:
        return None
    got = await agent.batch(agent.users.get.call(pid), agent.subscription.get.call(pid),
                            agent.traffic.month.call(pid), partial=True)
    refused = [x for x in got if isinstance(x, ApiError)]
    if refused:
        log.warning("доступ: вид профиля %s не собран — %s", pid,
                    ", ".join(f"{e.name} {dict(e.data)}" for e in refused))
        return None
    profile, sub, usage = got
    return view(profile, sub, usage)


__all__ = ["Seen", "own_profile", "whoami"]
