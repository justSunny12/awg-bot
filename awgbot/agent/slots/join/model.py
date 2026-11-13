"""model.py — типы договора сопряжения шлюза: запись сопряжения для текстов бота, итог команды, кода и
отмены, устройства администратора, которые могут стать шлюзом.

Тексты сообщения подключения бот собирает из записи сопряжения так же, как прежде из её словаря: поля
вида — те, что читают тексты и клавиатуры (имя, вид заявки, выпуск, кит, срок, адреса, с которых шлюз
приходил, и их имена хостов, «без бота», сообщение подключения), плюс `row` — есть ли строка слота
(имя слота в тексте — ссылкой на его карточку). Срок — строкой как в записи: экран разбирает его сам.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots.model import JoinId, JoinKind, Name, SlotId, When
from awgbot.proto.types import Addr4, Max, Min, Moment

JoinState = Literal["waiting", "connected", "accepted", "linked", "closing"]
JoinWait = Literal["ask", "wait", "gone"]                  # «✏️ Ввести код»: можно / шлюз не подключился / заявки нет
JoinResult = Literal[
    "ok",                    # код верный: слот записан
    "format",                # не похоже на код — попытка не тратится
    "wait",                  # шлюз ещё не подключился
    "wrong",                 # код не тот — попытка потрачена
    "refused",               # попытки кончились: заявка закрыта
    "gone",                  # заявки нет
    "expired",               # срок заявки вышел
]
Reason = Annotated[str, Max(2048)]                         # слова отказа возврата линка; пусто — возвращён


@dataclass(frozen=True)
class JoinHost:
    """Адрес, с которого шлюз приходил в сессию сопряжения, и имя хоста из его приветствия (пусто — не
    назвал)."""
    addr: Annotated[str, Max(64)]
    host: Annotated[str, Max(63)]


@dataclass(frozen=True)
class JoinMsg:
    """Сообщение подключения в чате администратора."""
    chat: int
    message: Annotated[int, Min(1)]


@dataclass(frozen=True)
class JoinRec:
    """Запись сопряжения слота: заявка, её вид и состояние, имя слота для текстов, выпуск для шлюза, кит,
    срок, адреса шлюза по порядку (последний — живой сессии) и их имена, «без бота» администратора,
    сообщение подключения (`None` — ещё не прислано) и есть ли строка слота (`row`)."""
    slot: SlotId
    join: JoinId
    kind: JoinKind
    state: JoinState
    name: Name
    version: Annotated[str, Max(24)]
    kit: bool
    expires: When
    endpoints: list[Annotated[str, Max(64)]]
    hosts: list[JoinHost]
    no_bot: bool
    msg: JoinMsg | None
    row: bool


@dataclass(frozen=True)
class Issued:
    """Команда для машины-шлюза. `kit` — выпуска на GitHub для этой версии нет (сервер на своей сборке):
    шлюз ставится только из набора. `rec` — запись новой заявки; `stale` — сообщение прежней команды
    того же слота, которая больше не действует (`None` — его не было)."""
    slot: SlotId
    join: JoinId
    command: Annotated[str, Max(4096)]
    expires_at: Moment
    kit: bool
    rec: JoinRec
    stale: JoinMsg | None


@dataclass(frozen=True)
class JoinVerdict:
    """Код с экрана шлюза: итог, попыток осталось, запись заявки (после верного кода — уже принятая; после
    закрытия — какой она была; `None` — заявки нет) и слова отказа возврата линка после закрытия (пусто —
    линк возвращён или закрытия не было)."""
    result: JoinResult
    left: Annotated[int, Min(0), Max(3)]
    rec: JoinRec | None = None
    revert: Reason = ""


@dataclass(frozen=True)
class JoinClosed:
    """Сопряжение отменено: запись, какой она была, и слова отказа возврата линка (пусто — возвращён)."""
    rec: JoinRec
    revert: Reason


@dataclass(frozen=True)
class Candidate:
    """Устройство администратора, выпущенное ботом и не занятое слотом: может стать шлюзом."""
    id: DeviceId
    name: Name
    address: Addr4


Candidates = list[Candidate]
