"""_join.py — типы договора slots: бот шлюза, сопряжение, итоги действий (часть `slots.model`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots.model._base import (BotIdent, BotToken, JoinId, JoinKind, JoinResult, JoinState, Name, Rekey,
                                            SlotId, Version)
from awgbot.proto.types import Addr4, Max, Min, Moment, SysText


# ── бот шлюза ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Bot:
    """Бот шлюза по номеру слота (строки слота может ещё не быть): токен на сервере есть, администратор решил
    «без бота», кто он (`None` — не известно); `token_print` — отпечаток нынешнего токена
    (`wire.gwchan.prints.section_print("token", токен)`, сам токен не выводится; пусто — токена нет): по нему
    соседи сверяют, сменился ли токен."""
    slot: SlotId
    token: bool
    off: bool
    identity: BotIdent | None
    token_print: Annotated[str, Max(64)] = ""


@dataclass(frozen=True)
class BotChoice:
    """Бот шлюза при сопряжении: токен, либо `keep` — токен у слота уже записан, либо ни того ни другого —
    шлюз без бота."""
    token: BotToken | None
    keep: bool = False


@dataclass(frozen=True)
class BotPut:
    """Токен записан: бот сменился (`new_bot`), шлюз на связи (`online` — раздел уходит сейчас)."""
    new_bot: bool
    online: bool


# ── сопряжение ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class JoinHost:
    """Адрес, с которого шлюз приходил в сессию сопряжения, и имя хоста из его приветствия (пусто — не назвал)."""
    addr: Addr4
    host: Annotated[str, Max(63)]


@dataclass(frozen=True)
class Join:
    """Сопряжение слота. `row` — строка слота уже есть (у нового слота до верного кода — нет); `kit` — выпуска
    этой версии в открытом доступе нет: шлюз ставится только из набора; `hosts` — адреса шлюза по порядку,
    последний — живой сессии; `left` — попыток кода осталось; `no_bot` — шлюз подключается без бота."""
    slot: SlotId
    id: JoinId
    kind: JoinKind
    state: JoinState
    name: Name
    row: bool
    version: Version
    kit: bool
    expires_at: Moment
    hosts: list[JoinHost]
    left: Annotated[int, Min(0), Max(3)]
    no_bot: bool


@dataclass(frozen=True)
class Issued:
    """Команда для машины-шлюза (секрет) и её заявка; `replaced` — заявка того же слота, переставшая действовать."""
    command: Annotated[str, Max(4096)]
    join: Join
    replaced: JoinId | None


@dataclass(frozen=True)
class Revert:
    """Возврат линка после закрытой заявки: вернулся ли; нет — чем кончился шаг службы хоста: `end` — отказ
    исполнителя либо срок (`Ran.end`), `why` — её код причины, `text` — хвост вывода; `end` пуст и `why` назван —
    отказ самой операции (`HostRefusal.code`)."""
    ok: bool
    end: Literal["", "refused", "timeout"]
    why: Annotated[str, Max(32)]
    text: SysText


@dataclass(frozen=True)
class JoinVerdict:
    """Код с экрана шлюза: итог, попыток осталось, заявка (после верного кода — принятая; после закрытия — какой
    была; `None` — заявки нет), возврат линка после закрытия (`None` — закрытия не было)."""
    result: JoinResult
    left: Annotated[int, Min(0), Max(3)]
    join: Join | None
    revert: Revert | None


@dataclass(frozen=True)
class JoinClosed:
    join: Join
    revert: Revert


@dataclass(frozen=True)
class Candidate:
    """Устройство администратора, выпущенное ботом и не занятое слотом: может стать шлюзом."""
    id: DeviceId
    name: Name
    address: Addr4


# ── итоги действий ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Removed:
    """Слот снят: бывшее устройство слота и его имя; `token_left` — токен бота снятого шлюза не убран из
    секретов агента."""
    device: DeviceId
    name: Name
    token_left: bool


@dataclass(frozen=True)
class RekeyStarted:
    """Смена ключей линка начата; `sent` — предложение ушло шлюзу этим вызовом."""
    rekey: Rekey
    sent: bool


@dataclass(frozen=True)
class OldUplink:
    """Слот, чей шлюз ещё не поднимал аплинк нового интерфейса переезда профилей; `no_bot` — подтверждать
    аплинк придётся на самом шлюзе."""
    slot: SlotId
    no_bot: bool
