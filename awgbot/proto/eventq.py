"""eventq.py — договор очереди событий: адресат, строка очереди, пачка подписчику, исходы доставки.

Этими словами интерфейс (подписчик) говорит с очередью агента — в одном процессе сейчас и по
проводу потом; у агента очередь — `agent/kernel/events`.

Событие в очереди — строка на адресата: одно событие для двух ролей лежит
двумя строками с общим номером события (`eid`), у каждой свой исход доставки.
Адресат — роль и участник; участник `0` значит «держатели роли на момент
доставки» (администратора могли сменить между выпуском и доставкой — событие
получит нынешний).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Mapping

# исходы доставки, которые называет подписчик
DELIVERED: Final = "delivered"                    # дошло хотя бы по одной привязке адресата
FAILED_NETWORK: Final = "failed_network"          # канал не ответил: событие ждёт дальше
FAILED_OTHER: Final = "failed_other"              # адресату в этом канале не доставить вовсе
OUTCOMES: Final = (DELIVERED, FAILED_NETWORK, FAILED_OTHER)

# состояния строки очереди
NEW: Final = "new"                                # ждёт подтверждения или срока
ACKED: Final = "acked"                            # подтверждена подписчиком
FAILED: Final = "failed"                          # доставить нельзя
EXPIRED: Final = "expired"                        # срок жизни вышел раньше доставки
REPLACED: Final = "replaced"                      # вытеснена более поздним событием своей нити
STATES: Final = (NEW, ACKED, FAILED, EXPIRED, REPLACED)


@dataclass(frozen=True)
class To:
    """Адресат события: роль и участник (`0` — держатели роли на момент доставки)."""

    role: str
    pid: int = 0


@dataclass(frozen=True)
class Event:
    """Строка очереди, как её получает подписчик."""

    seq: int
    eid: int
    at: str
    kind: str
    variant: str
    role: str
    pid: int
    urgency: str
    fields: Mapping[str, object]
    thread: str = ""
    until: str = ""
    state: str = NEW
    acked_by: str = ""
    mailed: str = ""                              # момент письма по этому событию; пусто — письма не было
    flaw: str = ""                                # чем событие не сошлось с каталогом: показывать запасным шаблоном
    actions: tuple[str, ...] = ()                 # кнопки события (из допустимых по каталогу)

    @property
    def name(self) -> str:
        return f"{self.kind}.{self.variant}" if self.variant else self.kind

    @property
    def to(self) -> To:
        return To(self.role, self.pid)


@dataclass(frozen=True)
class Digest:
    """Сводка после простоя одному адресату: сколько событий в каждой группе;
    `seqs` — строки, которые сводка подтверждает разом; `mailed` — сколько из
    них уже ушло письмом."""

    to: To
    groups: Mapping[str, int]
    seqs: tuple[int, ...]
    mailed: int = 0


@dataclass(frozen=True)
class Batch:
    """Что отдать подписчику: события по одному и сводки."""

    events: tuple[Event, ...] = ()
    digests: tuple[Digest, ...] = field(default_factory=tuple)
