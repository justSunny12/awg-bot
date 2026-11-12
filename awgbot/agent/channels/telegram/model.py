"""model.py — типы договора модуля channels.telegram (роль сервера).

У бота одного сервера в Telegram в каждый момент один получатель сообщений: либо
сам сервер (опрос), либо вторая сторона пары (приём сообщений на её адресе), пока
она несёт его пользователей. Переезд и возврат передают канал вместе с
пользователями. Договор говорит об этом словами «чей канал», «подготовить»,
«передать», «забрать» — как именно это делается в Telegram, знает только модуль
и исполнитель у бота.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Protocol

from awgbot.proto.types import Max, Min, Moment, Port

PeerName = Annotated[str, Max(64)]
Epoch = Annotated[int, Min(0)]                           # эпоха решений пары, под которой идёт передача
Detail = Annotated[str, Max(200)]


@dataclass(frozen=True)
class PeerRef:
    """Вторая сторона пары, которой готовится канал."""
    name: PeerName


# ── подготовить ──────────────────────────────────────────────────────────────
# ready — вторая сторона может принимать сообщения; wait — адреса Telegram ещё не собраны (повторить);
# failed — вход для сообщений не открыт (`why`); `wait` и `failed`, `port` и `sources` — в этом выпуске не возвращаются
ReadyState = Literal["ready", "wait", "failed"]
ReadyWhy = Literal["pool", "firewall", "peer"]           # нет адресов Telegram / вход не открылся / вторая сторона не ответила


@dataclass(frozen=True)
class Ready:
    """Вход для сообщений Telegram у второй стороны: `port` — на каком порту она
    их примет, `sources` — со скольких адресов Telegram вход открыт."""
    state: ReadyState
    port: Port | None = None
    sources: Annotated[int, Min(0)] = 0
    why: ReadyWhy | None = None


# ── передать ─────────────────────────────────────────────────────────────────
# handed — этот сервер перестал отвечать, последняя принятая пачка подтверждена; idle — он и не отвечал;
# failed — исполнитель не подтвердил (`why`); `idle` — в этом выпуске не возвращается
HandedState = Literal["handed", "idle", "failed"]


@dataclass(frozen=True)
class Handed:
    state: HandedState
    why: Detail = ""


# ── забрать ──────────────────────────────────────────────────────────────────
# taken — канал снова у этого сервера, очередь сообщений цела; retry — Telegram или исполнитель не
# ответили, повторить (`tries` — попыток подряд, `stuck` — их столько, что пора сказать человеку);
# refused — вторая сторона законно держит канал и передача не принудительная; `refused` — в этом выпуске не возвращается
TakenState = Literal["taken", "retry", "refused"]


@dataclass(frozen=True)
class Taken:
    state: TakenState
    tries: Annotated[int, Min(0)] = 0
    stuck: bool = False
    why: Detail = ""


# ── проверить ────────────────────────────────────────────────────────────────
# mine — отвечает этот сервер; peer — сообщения идут второй стороне; none — получателя нет;
# unknown — исполнитель или Telegram не ответили; `none` — в этом выпуске не возвращается
Owner = Literal["mine", "peer", "none", "unknown"]


@dataclass(frozen=True)
class Verdict:
    """Чей канал. `pending` — сообщений в очереди Telegram (`None` — неизвестно);
    `error` — последняя ошибка доставки, названная Telegram, и её момент."""
    owner: Owner
    pending: Annotated[int, Min(0)] | None = None
    error: Detail = ""
    error_at: Moment | None = None


# ── исполнитель ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class HookInfo:
    """Что Telegram говорит о получателе сообщений бота: адрес приёма (пусто —
    получателя-адреса нет), очередь, последняя ошибка доставки."""
    url: Annotated[str, Max(256)]
    pending: Annotated[int, Min(0)]
    error: Detail = ""
    error_at: Moment | None = None


class TgExec(Protocol):
    """Исполнитель канала: тот, у кого токен бота. Модуль зовёт его портом и сам в
    Telegram не ходит. Не ответил — `None` или `False`: модуль говорит `unknown`
    или `retry`, но не выдумывает исход."""

    def webhook_info(self) -> HookInfo | None:
        """Получатель сообщений бота по словам Telegram; не ответил — `None`."""

    def delete_webhook(self) -> bool:
        """Снять адрес приёма, не сбрасывая очередь сообщений."""

    def set_webhook(self, port: Port, cert: Annotated[str, Max(16 * 1024)]) -> bool:
        """Поставить адрес приёма на свой порт со своим сертификатом.
        В этом выпуске не зовётся."""

    def poll_start(self) -> bool:
        """Начать опрос: этот сервер отвечает сам."""

    def poll_stop(self) -> bool:
        """Остановить опрос; последняя принятая пачка подтверждается."""

    def release(self) -> bool:
        """Перестать отвечать совсем: опрос остановлен и не начнётся сам.
        В этом выпуске не зовётся."""


# Причины отказа `failed` (`data.why`)
NO_PAIR: Final = "no_pair"                               # пары нет: передавать канал некому
STALE_EPOCH: Final = "stale_epoch"                       # передача названа эпохой, которая уже не действует

__all__ = [
    "Detail", "Epoch", "Handed", "HandedState", "HookInfo", "NO_PAIR", "Owner", "PeerName", "PeerRef", "Ready",
    "ReadyState", "ReadyWhy", "STALE_EPOCH", "Taken", "TakenState", "TgExec", "Verdict",
]
