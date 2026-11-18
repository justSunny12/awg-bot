"""_say.py — что модуль users говорит сам: правка числа мест — владельцу, и сигнал «ответ `whoami`
устарел» (через `access.changed`). Всё — в транзакции записавшего: откат — ни события, ни сигнала.

Профиль администратора правку своих условий видит на экране — ему не пишут. У кого привязки чата нет,
тому и прежде не писали: адресата нет. Администратор, который правит, событием о своей правке не
узнаёт (её видит он сам): тумблер «уведомить пользователя» решает только, говорить ли владельцу.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from awgbot.agent.access import api as access_api
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.users.model import Person
from awgbot.proto.eventq import To

TERMS_CHANGED: Final = "evt_profile_terms_changed"


@dataclass(frozen=True)
class Say:
    events: Emitter
    access: access_api.Api

    def limit(self, person: Person, name: str, before: int, after: int, *, plain: bool) -> None:
        """«Изменено число мест» владельцу. `plain` — без кнопки «💳 Подписка»: место добавлено под
        новое устройство, а не правкой условий."""
        if person.admin or person.service or not person.reachable or person.participant is None:
            return
        self.events.emit(TERMS_CHANGED, "device_limit",
                         {"profile": {"id": int(person.profile), "name": name}, "before": int(before),
                          "after": int(after)},
                         to=[To(role="user", participant=int(person.participant))], actions=[] if plain else None)

    def changed(self) -> None:
        """Ответ `whoami` устарел у любого: участник профиля или сам профиль сменились."""
        self.access.changed(None)


__all__ = ["Say", "TERMS_CHANGED"]
