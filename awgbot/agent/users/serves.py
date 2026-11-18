"""serves.py — исполнение порта нижнего модуля `identity.Profiled`: есть ли у участника профиль — свой
или профиль-держатель (над `users.of_participant`). Им идентичность отличает участника, который здесь
только администратор второго сервера, от человека со своим профилем."""
from __future__ import annotations

from awgbot.agent.access.model import ParticipantId
from awgbot.agent.users.api import Api


class Profiled:
    def __init__(self, users: Api) -> None:
        self._users = users

    def __call__(self, participant: ParticipantId) -> bool:
        owned = self._users.of_participant(participant)
        return owned.own is not None or owned.guest is not None


__all__ = ["Profiled"]
