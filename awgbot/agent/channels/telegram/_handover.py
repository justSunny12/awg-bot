"""_handover.py — передача канала между серверами пары руками интерфейса: чей канал, подготовить,
передать, забрать. Кому канал положен, решает автомат права отвечать у `reserve`: здесь — транспорт.

В Telegram модуль сам не ходит: всё, что требует токена бота, делает исполнитель (`TgExec`), а он
живёт там, где бот и его опрос. Бот не подключён или не ответил — исход не выдумывается: `unknown`,
`retry`, `failed{no_adapter}`.

Порядок взятия: адрес приёма снят → слово «отвечаю я» паре (`Pair.took`) → опрос пошёл. Слово — в
нити вызывающего, между двумя вызовами исполнителя: внутри исполнителя никто не ждёт пула нитей,
который уже занят этим вызовом.

Счёт попыток взять канал — здесь, по ключу (эпоха, шаг): попытка другой эпохи того же шага начинает
счёт заново, удачная его снимает; эпоха, которая не прочиталась (0), — не другая, счёт идёт дальше.
Когда сказать человеку, решает вызывающий (`tell_at` — номер попытки); `stuck` выставляется ровно на
ней, до её исхода, — человек узнаёт о затянувшемся отказе, даже если именно эта попытка прошла. Счёт
живёт в памяти процесса.
"""
from __future__ import annotations

import threading
from typing import Final

from awgbot.agent.channels.telegram.api import Pair, TgExec
from awgbot.agent.channels.telegram.model import Epoch, Handed, HookInfo, PeerRef, Ready, Taken, Verdict
from awgbot.agent.kernel.wiring import Bind, Plug
from awgbot.proto.errors import ApiError


def owner_of(info: HookInfo | None) -> Verdict:
    """Ответ о получателе сообщений — вердиктом. Адрес приёма стоит — сообщения идут второй
    стороне (сервер свой адрес не ставит никогда); адреса нет — получатель этот сервер (его опрос сам
    возобновляется, когда адреса нет); не ответил — `unknown`."""
    if info is None:
        return Verdict(owner="unknown")
    return Verdict(owner="peer" if info.url else "mine", pending=info.pending, error=info.error,
                   error_at=info.error_at)


class Handover:
    """Канал Telegram сервера пары: передать, забрать, чей он, подготовить вход."""

    def __init__(self, *, tg: Plug[TgExec], pair: Bind[Pair]) -> None:
        self._tg: Final = tg
        self._pair: Final = pair
        self._tries: dict[tuple[int, str], int] = {}
        self._lock: Final = threading.Lock()

    def check(self) -> Verdict:
        try:
            info = self._tg.get().webhook_info()
        except ApiError:
            info = None                                  # интерфейса нет или Telegram не ответил
        return owner_of(info)

    def prepare(self, peer: PeerRef) -> Ready:
        """Сказать гостю, что принимать можно; отказ порта — исключением наверх, как у этого шага
        всегда. Порт и число адресов входа здесь не собираются: вход открывает и считает приём
        своими шагами."""
        self._pair.get().guest_allow()
        return Ready(state="ready")

    def hand(self, epoch: Epoch) -> Handed:
        try:
            stopped = self._tg.get().poll_stop()
        except ApiError:
            return Handed(state="failed", why="no_adapter")
        return Handed(state="handed") if stopped else Handed(state="failed", why="poll_stop")

    def take(self, epoch: Epoch, forced: bool, step: str = "", tell_at: int = 0) -> Taken:
        """`forced` исход не меняет: законность держания второй стороной решает автомат."""
        with self._lock:
            key = self._key(int(epoch), step)
            for other in [k for k in self._tries if k[1] == step and k != key]:
                del self._tries[other]                    # другая эпоха шага — попытки не подряд
            tries = self._tries.get(key, 0) + 1
            self._tries[key] = tries
        stuck = bool(tell_at) and tries == tell_at
        tg = self._tg.get()
        try:
            dropped = tg.delete_webhook()
        except ApiError:
            dropped = False
        if not dropped:
            return Taken(state="retry", tries=tries, stuck=stuck)
        with self._lock:
            self._tries.pop(key, None)
        self._pair.get().took()
        try:
            tg.poll_start()
        except ApiError:
            pass                                         # опрос бот пускает и сам по желаемому
        return Taken(state="taken", tries=tries, stuck=stuck)

    def _key(self, epoch: int, step: str) -> tuple[int, str]:
        """Ключ счёта под замком. Эпоха 0 — не прочиталась (база занята, отказ чтения): это не
        другая эпоха, а та же, что у счёта шага сейчас, — счёт не стирается. Настоящая эпоха после
        такой попытки берёт её счёт себе."""
        held = next((k for k in self._tries if k[1] == step), None)
        if held is None:
            return (epoch, step)
        if epoch == 0:
            return held
        if held[0] == 0:
            self._tries[(epoch, step)] = self._tries.pop(held)
        return (epoch, step)


__all__ = ["Handover", "owner_of"]
