"""live.py — память процесса модуля slots: то, что живёт до перезапуска и в базу не идёт.

Один объект на модуль (его держит общий контекст частей, `_ctx.Ctx.live`). Поля, которые читает одна часть, а
пишет другая, — здесь, чтобы частям не знать друг друга: счёт байт канала (пишет канал, вычитает линк в
`link_state`), отказ пинга (линк), отметки «уже сказано в журнале» (кто угодно — именем). Сессии слушателя, живая
сессия сопряжения и прочее, что видно только одной части, — память самой части.

`lock` — замок переходов слота: снятие, переезд на другую запись, смена ключей, сопряжение одного слота не идут
двумя потоками сразу (слушатель, такты и операции — разные потоки). Счёт байт канала, отказ пинга и отметки
«сказано» — под своим малым замком: замок переходов держится через шаги службы хоста (скрипт линка — до 110 с), а
счёт идёт на каждом слове каждой сессии и отказ пинга читает каждое чтение линка — под общим замком на время шага
встали бы сессии всех слотов и карточки шлюзов.

Счётчики для улик (`traffic`) — счётчики ядра за вычетом байт канала, сдвинутые вверх ровно настолько, чтобы не
уйти ниже нуля. Счётчики ядра обнуляются при переподъёме линка (смена ключей, приём линка, сброс), счёт канала
процесса — нет: простое «не ниже нуля» держало бы улики нулевыми, пока трафик после переподъёма не перекроет весь
канал за жизнь процесса. Улики судят по приросту между замерами, а сдвиг меняется только в замер, где разность
ушла бы ниже нуля, — прирост от трафика пользователей виден сразу.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Final

LEFT_MAX: Final = 64                     # записей устройств, ушедших недавно (номера записей не повторяются)
# накладные на сообщение канала поверх строки — заголовки TCP/IP, конверт AWG, встречный ACK, с запасом; каждое
# сообщение (в любую сторону) прибавляет их к обоим счётчикам
MSG_OVERHEAD: Final = 200


@dataclass
class Live:
    lock: threading.RLock = field(default_factory=threading.RLock)
    _mem: threading.Lock = field(default_factory=threading.Lock)       # счётчики и отметки: без шагов под ним
    _ping_failed: dict[int, float] = field(default_factory=dict)       # слот → когда пинг отказал (монотонные часы)
    channel_rx: dict[int, int] = field(default_factory=dict)           # слот → байт канала от шлюза с накладными
    channel_tx: dict[int, int] = field(default_factory=dict)           # слот → байт канала шлюзу с накладными
    _lift: dict[int, tuple[int, int]] = field(default_factory=dict)    # слот → сдвиг счётчиков улик (rx, tx), ≥ 0
    told: set[str] = field(default_factory=set)                        # «уже сказано в журнале»: имя отметки
    # записи устройств, по которым уже прошёл уход (`devices.Lifecycle.device_leaving`): снятие устройства уводит
    # обе записи пары в одной транзакции — слот, переведённый на вторую, не должен вернуться на первую. Отметка
    # видна сразу (следующему уходу той же транзакции); откат транзакции её снимает (`leaving`)
    left: deque[int] = field(default_factory=lambda: deque(maxlen=LEFT_MAX))

    def leaving(self, device: int, after_rollback: Callable[[Callable[[], None]], None]) -> None:
        """Запись устройства уходит в транзакции потока. `after_rollback` — шаг ядра «после отката внешней
        транзакции»: откатившийся уход отметки не оставляет (иначе следующий уход второй записи пары снял бы слот
        вместо перевода на живую первую)."""
        with self._mem:
            self.left.append(int(device))
        after_rollback(lambda: self._back(int(device)))

    def _back(self, device: int) -> None:
        with self._mem:
            try:
                self.left.remove(device)
            except ValueError:                           # вытеснена пределом памяти — снимать нечего
                pass

    def has_left(self, device: int) -> bool:
        """Уход записи уже прошёл (закоммичен либо идёт в ещё открытой транзакции)."""
        with self._mem:
            return int(device) in self.left

    def channel_add(self, slot: int, rx: int = 0, tx: int = 0) -> None:
        with self._mem:
            self.channel_rx[int(slot)] = self.channel_rx.get(int(slot), 0) + max(0, int(rx)) + MSG_OVERHEAD
            self.channel_tx[int(slot)] = self.channel_tx.get(int(slot), 0) + max(0, int(tx)) + MSG_OVERHEAD

    def channel_bytes(self, slot: int) -> tuple[int, int]:
        with self._mem:
            return self.channel_rx.get(int(slot), 0), self.channel_tx.get(int(slot), 0)

    def traffic(self, slot: int, rx: int, tx: int) -> tuple[int, int]:
        """Счётчики ядра `rx`/`tx` линка слота → счётчики для улик: за вычетом байт канала, не ниже нуля, с
        приростом между замерами как у разности (шапка модуля)."""
        with self._mem:
            n = int(slot)
            raw_rx = int(rx) - self.channel_rx.get(n, 0)
            raw_tx = int(tx) - self.channel_tx.get(n, 0)
            up_rx, up_tx = self._lift.get(n, (0, 0))
            up_rx, up_tx = max(up_rx, -raw_rx), max(up_tx, -raw_tx)
            self._lift[n] = (up_rx, up_tx)
            return raw_rx + up_rx, raw_tx + up_tx

    def ping_fail(self, slot: int, at: float) -> None:
        """Пинг слота не ответил в момент `at` (монотонные часы)."""
        with self._mem:
            self._ping_failed[int(slot)] = float(at)

    def ping_ok(self, slot: int) -> None:
        with self._mem:
            self._ping_failed.pop(int(slot), None)

    def ping_failed_at(self, slot: int) -> float | None:
        """Когда пинг слота не ответил последний раз; не было — `None`."""
        with self._mem:
            return self._ping_failed.get(int(slot))

    def tell_once(self, mark: str) -> bool:
        """Отметка «сказано»: `True` — впервые за процесс."""
        with self._mem:
            if mark in self.told:
                return False
            self.told.add(mark)
            return True

    def forget(self, slot: int) -> None:
        """Слот снят: его память прочь (отметки — те, что начинаются «<номер>:»)."""
        with self._mem:
            self._ping_failed.pop(int(slot), None)
            self.channel_rx.pop(int(slot), None)
            self.channel_tx.pop(int(slot), None)
            self._lift.pop(int(slot), None)
            self.told = {m for m in self.told if not m.startswith(f"{int(slot)}:")}


__all__ = ["LEFT_MAX", "MSG_OVERHEAD", "Live"]
