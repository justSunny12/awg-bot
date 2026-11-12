"""acks.py — действия «после доставки» событий этой установки.

Событие каталога может назвать действие (`after_ack`): то, что делается, когда
событие дошло до адресата, а не когда выпущено, — отметка «сказано», взвод тревоги,
закрытие месяца копии. Не дошло — действия нет, и следующий такт скажет снова.
Здесь — таблица «имя действия → что сделать» сборки сервера AWG и сборки шлюза;
действие исполняется в транзакции подтверждения доставки (отказ действия —
подтверждения нет, событие доставят ещё раз).

Имя — `<модуль>.<действие>`; модуля в сборке нет (гостевой экземпляр, шлюз без
бота) — нет и его действий: событий этого модуля сборка не выпускает.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Mapping

from awgbot.agent.kernel.events import Event, Events
from awgbot.agent.kernel.events.queue import AfterAck

if TYPE_CHECKING:
    from awgbot.agent.gwserver import GwServer
    from awgbot.agent.server import Server


def server(agent: "Server") -> dict[str, AfterAck]:
    """Действия сборки сервера AWG."""
    table: dict[str, AfterAck] = {}
    backups = agent.backups
    if backups is not None:
        def missed_told(ev: Event) -> None:
            backups.missed_told(str(ev.fields["month"]))
        table["backups.missed_told"] = missed_told
    return table


def gateway(agent: "GwServer") -> dict[str, AfterAck]:
    """Действия сборки шлюза."""
    return {}


def wire(events: Events, table: Mapping[str, AfterAck]) -> None:
    for name, fn in table.items():
        events.on_ack(name, fn)
