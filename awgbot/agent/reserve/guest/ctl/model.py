"""model.py — типы локального канала бот резерва ↔ гостевой экземпляр (класс клиента `guest` слушателя агента).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max, Moment

# потолок строки локального канала (байт): реплика гостя едет одним словом `replica(blob)` шестнадцатеричной
# строкой и бывает десятки мегабайт — предел канала пары (`envelope.MAX_LINE`, 256 КБ) её не пропустил бы; строка
# длиннее — сессия закрывается (гость переподключится)
LINE_MAX: Final = 64 * 1024 * 1024 + 1024


@dataclass(frozen=True)
class GuestJrn:
    """Журнал гостя: эпоха, последний номер, точка расхождения с основой; `cut` — граница решений основы: момент
    запуска процесса открытия по аварийному коду (часы этого хоста; его кладёт процесс открытия в строку эпохи гостя),
    решения основы не раньше него при восстановлении связи отбрасываются; открыт не кодом —
    `None`."""
    e: int
    last: int
    fork: int
    cut: Moment | None = None


@dataclass(frozen=True)
class PrimaryState:
    """Что бот резерва знает о сервере основы: на связи / молчит / недоступен (с какого момента), здоров ли и
    предлагает ли возврат."""
    status: Literal["alive", "suspect", "dead"]
    since: Moment | None
    healthy: bool
    can_return: bool


@dataclass(frozen=True)
class HostedState:
    """Бот резерва — гостю: имя и адрес резерва, с какого момента и почему несёт пользователей, основа, рычаг
    возврата, имя основы, РФ-доступ через шлюзы резерва и его /30, почему вебхук сейчас не ставить (`tg_hold`:
    Telegram у основы — пульт; пусто — ставить можно)."""
    name: Annotated[str, Max(64)]
    self_host: Annotated[str, Max(253)]
    since: Moment | None
    reason: Literal["button", "dead", "rf", "code"]
    primary: PrimaryState
    return_immediate: bool
    own_name: Annotated[str, Max(64)]
    rf_via: bool
    rf_cidr: Annotated[str, Max(18)]
    tg_hold: Literal["", "pult"]


WebhookState = Literal["stalled", "foreign", "ours"]

__all__ = ["GuestJrn", "HostedState", "LINE_MAX", "PrimaryState", "WebhookState"]
