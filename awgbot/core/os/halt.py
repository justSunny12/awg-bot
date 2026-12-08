"""halt.py — «остановка службы хоста началась»: общее модулей, которое будит длинные чтения.

Длинные чтения агента (ожидание правки конфига, ожидание итога задания) висят в потоках
исполнителя до своего срока. Остановка, которая ждала бы их, длилась бы этот срок на каждом
обновлении без всякой пользы: ответа остановленный агент уже не ждёт. Отметка ставится один раз
и назад не снимается; ждать её можно и вместе с событиями ядра — по читаемому концу трубы
(`fileno`) в `select`.
"""
from __future__ import annotations

import os
import threading
from typing import Final


class Halt:
    def __init__(self) -> None:
        self._event: Final = threading.Event()
        self._lock: Final = threading.Lock()
        # трубу заводит первый, кому она нужна: общее модулей собирается и там, где наблюдения
        # ядром нет вовсе (стенды, не Linux), — дескрипторы ему ни к чему
        self._pipe: tuple[int, int] | None = None

    def set(self) -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
            if self._pipe is not None:
                os.write(self._pipe[1], b"\0")

    def is_set(self) -> bool:
        return self._event.is_set()

    def wait(self, seconds: float) -> bool:
        """Ждать остановку до `seconds`; `True` — началась."""
        return self._event.wait(max(0.0, seconds))

    def fileno(self) -> int:
        """Читаемый конец трубы: готов к чтению с начала остановки и до конца процесса."""
        with self._lock:
            if self._pipe is None:
                self._pipe = os.pipe()                   # дескрипторы не наследуются программами
                if self._event.is_set():
                    os.write(self._pipe[1], b"\0")
            return self._pipe[0]

    def __del__(self) -> None:
        pipe = getattr(self, "_pipe", None)
        if pipe is not None:
            for fd in pipe:
                try:
                    os.close(fd)
                except OSError:
                    pass


__all__ = ["Halt"]
