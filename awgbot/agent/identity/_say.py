"""_say.py — что модуль говорит о себе: событие о смене доступа администратора и сигнал «ответ
`whoami` устарел» (через `access.changed`). Всё — в транзакции записавшего: откат — ни события, ни
сигнала.

О смене доступа должны узнать все, кто его имел: событие адресовано администратору целиком
(доставка — по всем его аккаунтам), поле `account` называет предъявивший аккаунт — интерфейс по
нему узнаёт, кому это не новость. Код, ничего не изменивший (`same`: аккаунт уже был
администратором, привязки те же), тревожить нечем — события нет. Письмом о смене доступа уходят
`added` и `replaced` (признак записи каталога), «первый» — нет: прежних аккаунтов, которые могли
потерять, ещё не было.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from awgbot.agent.access import api as access_api
from awgbot.agent.identity.model import Claimed
from awgbot.agent.kernel.events import Emitter
from awgbot.proto.eventq import To
from awgbot.proto.types import Actor

ACCESS_CHANGED: Final = "evt_service_admin_access_changed"


@dataclass(frozen=True)
class Say:
    events: Emitter
    access: access_api.Api

    def access_changed(self, done: Claimed, subject: str, label: str, handle: str) -> None:
        if done.change is None or done.change == "same":
            return
        account: dict[str, object] = {"provider": "telegram", "subject": subject, "name": label}
        if handle:
            account["handle"] = handle
        self.events.emit(ACCESS_CHANGED, done.change, {"account": account},
                         to=[To(role="admin", participant=done.participant)])

    def changed(self, actor: str | None = None) -> None:
        """Ответ `whoami` у `actor` (`None` — у любого) устарел."""
        self.access.changed(Actor(actor) if actor is not None else None)


__all__ = ["ACCESS_CHANGED", "Say"]
