"""ops.py — исполнение договора модуля channels.telegram на сервере пары.

В Telegram модуль сам не ходит: всё, что требует токена бота, делает исполнитель
(`TgExec`), а он живёт там, где бот и его опрос. Что модулю нужно от прежнего слоя,
приходит портами (`Ports`): запомнить «отвечает этот сервер» — это слово читает весь
переезд, и пишет его тот же писатель, что и прежде; сказать гостевому экземпляру,
что принимать сообщения можно.

Порядок взятия — тот же, что у управления опросом: вебхук снят → слово «отвечаю я»
записано → опрос пошёл. Запись — в нити вызывающего, между двумя вызовами исполнителя:
внутри исполнителя никто не ждёт пула нитей, который уже занят этим вызовом.

Счёт попыток взять канал — здесь, по ключу (эпоха, вид шага): попытка другой эпохи
того же шага начинает счёт заново, удачная его снимает; эпоха, которая не прочиталась
(0), — не другая, счёт идёт дальше. Когда сказать человеку, решает
вызывающий (`tell_at` — номер попытки); `stuck` выставляется ровно на ней, до её
исхода, — человек узнаёт о затянувшемся отказе, даже если именно эта попытка прошла.
Текст и адресат — тоже у вызывающего. Счёт живёт в памяти процесса.
"""
from __future__ import annotations

import threading
from typing import Final, Protocol

from awgbot.agent.channels.telegram import right
from awgbot.agent.channels.telegram.model import Epoch, Handed, PeerRef, Ready, Taken, TgExec, Verdict


class Ports(Protocol):
    """Прежний слой для модуля канала."""

    def mine(self) -> None:
        """Запомнить слово «отвечает этот сервер»: вебхук снят, опрос здесь."""

    def allow(self) -> None:
        """Сказать гостевому экземпляру второй стороны, что принимать сообщения можно.
        Не вышло — `OSError` с причиной: её называет вызывающий."""


class Telegram:
    """Канал Telegram сервера пары: передать, забрать, чей он, подготовить вход."""

    def __init__(self, *, ports: Ports, executor: TgExec | None = None) -> None:
        self._ports: Final = ports
        self._exec: Final = executor
        self._tries: dict[tuple[int, str], int] = {}
        self._lock: Final = threading.Lock()

    def prepare(self, peer: PeerRef) -> Ready:
        """Сказать гостю, что принимать можно; отказ порта — исключением наверх, как
        прежде у этого шага. Порт и число адресов входа здесь не собираются: вход
        открывает и считает приём своими шагами."""
        self._ports.allow()
        return Ready(state="ready")

    def hand(self, epoch: Epoch) -> Handed:
        """Опрос остановлен, последняя пачка подтверждена. Исполнителя нет или пачка не
        подтвердилась — `failed`."""
        if self._exec is None or not self._exec.poll_stop():
            return Handed(state="failed", why="poll_stop")
        return Handed(state="handed")

    def take(self, epoch: Epoch, forced: bool, *, step: str = "", tell_at: int = 0) -> Taken:
        """Снять вебхук без сброса очереди, запомнить «отвечаю я», пустить опрос. Telegram не
        ответил — `retry` с номером попытки подряд по ключу (`epoch`, `step`); `stuck` —
        на попытке `tell_at` (0 — не говорить). `forced` исход не меняет."""
        with self._lock:
            key = self._key(int(epoch), step)
            for other in [k for k in self._tries if k[1] == step and k != key]:
                del self._tries[other]                    # другая эпоха шага — попытки не подряд
            tries = self._tries.get(key, 0) + 1
            self._tries[key] = tries
        stuck = bool(tell_at) and tries == tell_at
        if self._exec is None or not self._exec.delete_webhook():
            return Taken(state="retry", tries=tries, stuck=stuck)
        with self._lock:
            self._tries.pop(key, None)
        self._ports.mine()
        self._exec.poll_start()
        return Taken(state="taken", tries=tries, stuck=stuck)

    def _key(self, epoch: int, step: str) -> tuple[int, str]:
        """Ключ счёта под замком. Эпоха 0 — не прочиталась (база занята, отказ чтения): это не
        другая эпоха, а та же, что у счёта шага сейчас, — счёт не стирается. Настоящая эпоха
        после такой попытки берёт её счёт себе."""
        held = next((k for k in self._tries if k[1] == step), None)
        if held is None:
            return (epoch, step)
        if epoch == 0:
            return held
        if held[0] == 0:
            self._tries[(epoch, step)] = self._tries.pop(held)
        return (epoch, step)

    def tries(self, epoch: Epoch, step: str) -> int:
        """Сколько попыток подряд под ключом сейчас (для журнала и проверок)."""
        with self._lock:
            return self._tries.get((int(epoch), step), 0)

    def check(self) -> Verdict:
        """Спросить Telegram, чей канал; исполнителя нет или он не ответил — `unknown`."""
        return right.owner_of(None if self._exec is None else self._exec.webhook_info())
