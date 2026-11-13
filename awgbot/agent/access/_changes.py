"""_changes.py — точка «состав доступа изменился»: исполнение порта `Changes` договора.

Ответ «кто я» клиент помнит короткое время, чтобы не спрашивать агента на каждое
событие. Что ответ устарел, клиент сам узнать не может: запись сделал другой актор,
другой вход (терминал, второй бот), такт или вторая сторона пары. Поэтому пишущий
говорит точке (`changed`), а сборка процесса подписывает на неё того, кто помнит
(`subscribe`). Пока агент и бот — один процесс, подписчик зовётся прямо отсюда; с
разделением процессов та же точка выпустит служебное событие провода — пишущие
этого не заметят.

Точка одна на процесс: пишущие — и модули агента, и прежний слой (база на поток,
хранилище журнала пары), которым объекта сборки взять неоткуда, а память «кто это»
в процессе одна.

Говорят точке из любого потока (коммит базы — из рабочего потока, тела резерва — из
потока канала пары). Подписчики зовутся тут же, в потоке сказавшего, и без замка:
перечень подписчиков заменяется целиком, обход идёт по снятому перечню — сказавший
не ждёт подписки, идущей в другом потоке. Отказ подписчика запись не роняет и
остальным подписчикам не мешает: строка в журнал.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.proto.types import Actor

log = logging.getLogger("awgbot.agent")

Listener = Callable[[Actor | None], None]


class Point:
    def __init__(self) -> None:
        self._lock: Final = threading.Lock()
        self._listeners: tuple[Listener, ...] = ()

    def subscribe(self, fn: Listener) -> None:
        with self._lock:
            if fn not in self._listeners:                 # повторная сборка в том же процессе — подписка одна
                self._listeners = (*self._listeners, fn)

    def unsubscribe(self, fn: Listener) -> None:
        with self._lock:
            self._listeners = tuple(f for f in self._listeners if f != fn)

    def changed(self, actor: Actor | None = None) -> None:
        for fn in self._listeners:
            try:
                fn(actor)
            except Exception as e:                        # noqa: BLE001 — подписчик не роняет запись
                log.warning("доступ: подписчик смены состава доступа отказал: %s", e)


POINT: Final = Point()
