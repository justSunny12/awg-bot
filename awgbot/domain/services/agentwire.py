"""
agentwire.py — модули агента над базой прежнего слоя: сборка и порты.

Модули агента (идентичность, права и те, что переезжают следом) работают на
том же ядре базы, что и прежний слой, — одна транзакция потока на всех. Что
модулям нужно от областей, которые ещё не переехали, прежний слой отдаёт
портами отсюда; область переехала — её порт отсюда уходит.
"""
from __future__ import annotations

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.server import Agent
from awgbot.domain.services import agentports_mail, agentports_subscription, agentports_traffic
from awgbot.util import timeutil


class _Owners:
    """Кто чем владеет — по базе прежнего слоя (порт модуля прав)."""

    def __init__(self, db) -> None:
        self._db = db

    def profile_of(self, participant: int) -> tuple[int | None, int | None, str]:
        return self._db.profiles_of_participant(participant)

    def held(self, holder: int) -> list[int]:
        return [d.id for d in self._db.list_held_devices(holder)]

    def device_owners(self, device: int) -> tuple[int | None, int | None]:
        dev = self._db.get_device(device)
        return (None, None) if dev is None else (dev.client_id, dev.holder_client_id)


def build(services) -> Agent:
    """Агент над базой прежнего слоя `services`. Часы — те же, что у прежнего слоя
    (один «сейчас» у обеих половин перехода); помощник времени берётся при каждом
    обращении, а не при сборке: подмена `timeutil.now` действует и на модули агента."""
    db = services.db
    clock = Clock(now=lambda: timeutil.now(),
                  add_period=lambda at, kind, extra: timeutil.add_period(at, kind, extra_seconds=extra))
    return Agent(db._kernel, clock=clock, owners=_Owners(db),
                 profiled=lambda participant: db.profiles_of_participant(participant)[:2] != (None, None),
                 subscription=agentports_subscription.ports(services),
                 mail=agentports_mail.ports(resumer=agentports_mail.resumer_for(services)),
                 traffic=agentports_traffic.ports(services))
