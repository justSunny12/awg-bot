"""api.py — договор модуля channels.telegram: узкий интерфейс к переезду.

Переезд и возврат пользователей передают канал Telegram вместе с ними и зовут
ровно эти четыре операции: подготовить вход второй стороне, передать ей канал,
забрать его обратно, проверить, чей он. Что стоит за ними в Telegram, переезд не
знает. Все операции — для модулей агента своего процесса: с провода закрыты.

Исполняет операции тот, у кого токен бота: модуль зовёт его портом. Не ответил —
`check` говорит `unknown`, `take` — `retry`: исход не выдумывается.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.channels.telegram.model import Epoch, Handed, PeerRef, Ready, Taken, Verdict
from awgbot.proto.ops import act, read


class Api(Protocol):
    @act(time="script")
    def prepare(self, peer: PeerRef) -> Ready:
        """Подготовить второй стороне вход для сообщений Telegram: адреса
        Telegram собраны, вход на её порту открыт, ей сказано, что принимать
        можно. Повтор ничего не ломает. Пары нет — `failed{why: no_pair}`.
        Отказ `no_pair` — в этом выпуске не возвращается."""

    @act(time="script")
    def hand(self, epoch: Epoch) -> Handed:
        """Передать канал: этот сервер перестаёт отвечать, последняя принятая
        пачка сообщений подтверждена — вторая сторона не получит её повторно.
        Эпоха уже не действует — `failed{why: stale_epoch}`.
        Отказ `stale_epoch` — в этом выпуске не возвращается."""

    @act(time="script")
    def take(self, epoch: Epoch, forced: bool) -> Taken:
        """Забрать канал себе, не теряя очередь сообщений. `forced` — вторая
        сторона недоступна или её право истекло: забрать, не спрашивая её.
        Telegram не ответил — `retry` со счётом попыток подряд; счёт ведёт модуль.
        Эпоха уже не действует — `failed{why: stale_epoch}`.
        Исход `refused` и отказ `stale_epoch` — в этом выпуске не возвращаются."""

    @read
    def check(self) -> Verdict:
        """Чей сейчас канал, по словам Telegram: этого сервера, второй стороны,
        ничей; исполнитель или Telegram не ответили — `unknown`."""
