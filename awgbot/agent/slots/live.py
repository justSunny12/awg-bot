"""live.py — память процесса модуля slots: то, что живёт до перезапуска и в базу не идёт.

Один объект на модуль (его держит общий контекст частей, `_ctx.Ctx.live`). Поля, которые читает одна часть, а
пишет другая, — здесь, чтобы частям не знать друг друга: счёт байт канала (пишет канал, вычитает линк в
`link_state`), отказ пинга (линк), отметки «уже сказано в журнале» (кто угодно — именем). Сессии слушателя, живая
сессия сопряжения и прочее, что видно только одной части, — память самой части.

`lock` — замок переходов слота: снятие, переезд на другую запись, смена ключей, сопряжение одного слота не идут
двумя потоками сразу (слушатель, такты и операции — разные потоки). Счёт байт канала и отметки «сказано» — под
своим малым замком: замок переходов держится через шаги службы хоста, а счёт идёт на каждом слове каждой сессии —
под общим замком на время шага встали бы сессии всех слотов.
"""
from __future__ import annotations

import functools
import threading
import weakref
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Final

LEFT_MAX: Final = 64                     # записей устройств, ушедших недавно (номера записей не повторяются)
# накладные на сообщение канала поверх строки — заголовки TCP/IP, конверт AWG, встречный ACK, с запасом; каждое
# сообщение (в любую сторону) прибавляет их к обоим счётчикам
MSG_OVERHEAD: Final = 200


class _Leaving:
    """Записи устройств, ушедшие в ещё не закоммиченной транзакции потока. Сильная ссылка на него — только у
    действия после коммита этой транзакции: откат действие выбрасывает, и отметки уходят вместе с ним (у ядра нет
    шага «после отката», а отметка отката, оставшаяся в памяти, снимала бы слот вместо перевода на живую запись)."""
    __slots__ = ("devices", "__weakref__")

    def __init__(self) -> None:
        self.devices: list[int] = []


@dataclass
class Live:
    lock: threading.RLock = field(default_factory=threading.RLock)
    _mem: threading.Lock = field(default_factory=threading.Lock)       # счётчики и отметки: без шагов под ним
    ping_failed: dict[int, float] = field(default_factory=dict)        # слот → когда пинг отказал (монотонные часы)
    channel_rx: dict[int, int] = field(default_factory=dict)           # слот → байт канала от шлюза с накладными
    channel_tx: dict[int, int] = field(default_factory=dict)           # слот → байт канала шлюзу с накладными
    told: set[str] = field(default_factory=set)                        # «уже сказано в журнале»: имя отметки
    # записи устройств, по которым уже прошёл уход (`devices.Lifecycle.device_leaving`): снятие устройства уводит
    # обе записи пары в одной транзакции — слот, переведённый на вторую, не должен вернуться на первую. Сюда — только
    # закоммиченные уходы; уходы идущей транзакции потока — в `_tx` (`leaving`, `has_left`)
    left: deque[int] = field(default_factory=lambda: deque(maxlen=LEFT_MAX))
    _tx: threading.local = field(default_factory=threading.local)

    def leaving(self, device: int, after_commit: Callable[[Callable[[], None]], None]) -> None:
        """Запись устройства уходит в транзакции потока: следующие уходы той же транзакции её видят (`has_left`), в
        `left` она ложится с коммитом (`after_commit` — шаг после коммита внешней транзакции), откат её снимает."""
        ref: weakref.ref[_Leaving] | None = getattr(self._tx, "leaving", None)
        cur = ref() if ref is not None else None
        if cur is not None:
            cur.devices.append(int(device))
            return
        cur = _Leaving()
        cur.devices.append(int(device))
        self._tx.leaving = weakref.ref(cur)
        after_commit(functools.partial(self._committed, cur))     # вне транзакции ядро зовёт сразу

    def _committed(self, cur: _Leaving) -> None:
        self._tx.leaving = None
        self.left.extend(cur.devices)

    def has_left(self, device: int) -> bool:
        """Уход записи уже прошёл: закоммичен либо идёт в этой же транзакции потока."""
        ref: weakref.ref[_Leaving] | None = getattr(self._tx, "leaving", None)
        cur = ref() if ref is not None else None
        return int(device) in self.left or (cur is not None and int(device) in cur.devices)

    def channel_add(self, slot: int, rx: int = 0, tx: int = 0) -> None:
        with self._mem:
            self.channel_rx[int(slot)] = self.channel_rx.get(int(slot), 0) + max(0, int(rx)) + MSG_OVERHEAD
            self.channel_tx[int(slot)] = self.channel_tx.get(int(slot), 0) + max(0, int(tx)) + MSG_OVERHEAD

    def channel_bytes(self, slot: int) -> tuple[int, int]:
        with self._mem:
            return self.channel_rx.get(int(slot), 0), self.channel_tx.get(int(slot), 0)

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
            self.ping_failed.pop(int(slot), None)
            self.channel_rx.pop(int(slot), None)
            self.channel_tx.pop(int(slot), None)
            self.told = {m for m in self.told if not m.startswith(f"{int(slot)}:")}


__all__ = ["LEFT_MAX", "MSG_OVERHEAD", "Live"]
