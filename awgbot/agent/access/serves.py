"""serves.py — исполнения портов модуля access «соседа в роли нет».

Портов нижних модулей `access` не исполняет (нижних у него нет); здесь — что значит отсутствие
соседа для его собственных портов, это решает тот, кто порт объявил:
- `NoOwners` — шлюз: профилей и устройств нет. Участник без профиля и без переданного, у
  устройства нет ни владельца, ни держателя — правило владения цели никогда не проходит;
- `NoFence` — роль без пары серверов: ограждения не бывает.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId, HeldRef, Name, ParticipantId, ProfileId


class NoOwners:
    def profile_of(self, participant: ParticipantId) -> tuple[ProfileId | None, ProfileId | None, Name]:
        return None, None, ""

    def held(self, holder: ProfileId) -> list[HeldRef]:
        return []

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        return None, None


class NoFence:
    def fenced(self) -> bool:
        return False


__all__ = ["NoFence", "NoOwners"]
