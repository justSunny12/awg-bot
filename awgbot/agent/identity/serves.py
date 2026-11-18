"""serves.py — исполнение порта нижнего модуля `access.Actors` и исполнения своих портов «соседа в
роли нет».

- `Actors` — участник актора для проверок прав: над своими чтениями привязок и ролей (`of_binding`,
  `admin`); зовётся под снимком проверки — чтения идут в нём же;
- `NoCompletes` — шлюз: кодов с целью там не выпускают, предъявленный такой код достраивать некому
  (`failed{target_gone}`, предъявление откатывается);
- `NoProfiles` — профилей нет ни у кого;
- `NoPeer` — пары нет: администратора второго сервера никто не называет.
"""
from __future__ import annotations

from awgbot.agent.access.api import Seen
from awgbot.agent.access.model import ParticipantId, Via
from awgbot.agent.identity import rows
from awgbot.agent.identity.api import Api
from awgbot.agent.identity.model import TARGET_GONE, BindingRef, Claimed


class Actors:
    def __init__(self, identity: Api) -> None:
        self._identity = identity

    def of_actor(self, provider: Via, subject: str) -> Seen | None:
        found = self._identity.of_binding(provider, subject)
        if found is None:
            return None
        return Seen(participant=found.id, roles=list(found.roles), name=found.name)

    def unclaimed(self) -> bool:
        return self._identity.admin() is None


class NoCompletes:
    def __call__(self, claimed: Claimed) -> None:
        raise rows.failed(TARGET_GONE)


class NoProfiles:
    def __call__(self, participant: ParticipantId) -> bool:
        return False


class NoPeer:
    def __call__(self) -> list[BindingRef]:
        return []


__all__ = ["Actors", "NoCompletes", "NoPeer", "NoProfiles"]
