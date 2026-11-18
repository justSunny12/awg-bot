"""serves.py — исполнение порта нижнего модуля `identity.Completes` назначения `profile`: достройка
приглашения в транзакции `identity.claim` (`_claim.py`). Её отказ (`has_access`, `target_gone` и
отказы шагов) отменяет предъявление целиком — код остаётся живым. Строится над `Api`, который отдала
`people/build.py`: тело — закрытая часть исполнителя этого модуля."""
from __future__ import annotations

from awgbot.agent.identity.model import Claimed
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.people.api import Api
from awgbot.agent.people.ops import People


class Invites:
    def __init__(self, people: Api) -> None:
        if not isinstance(people, People):
            raise AssemblyError("people ports: executor of another assembly")
        self._people = people

    def __call__(self, claimed: Claimed) -> None:
        self._people._invite_claimed(claimed)


__all__ = ["Invites"]
