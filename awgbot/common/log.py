"""log.py — идентификатор запроса в строке журнала.

Каждая часть пишет в journald своим юнитом; чтобы цепочку «бот → агент →
core» было видно одной командой `journalctl … | grep b17`, обработчик запроса
кладёт его идентификатор в контекст, а фильтр журнала добавляет к записи поле
`req`: `req=b17` у агента, `req=b17>a52` у core (агент передал свой вызов с
приставкой исходного).
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import threading
import time
from typing import Final, Iterator

# буква части-источника в идентификаторе запроса
LETTERS: Final[dict[str, str]] = {"bot": "b", "agent": "a", "core": "c", "cli": "x", "guest": "g"}

_req: contextvars.ContextVar[str] = contextvars.ContextVar("awgbot_req", default="")


def current() -> str:
    """Идентификатор запроса, который сейчас обрабатывается; вне запроса — пусто."""
    return _req.get()


def origin(part: str, number: int) -> str:
    """Идентификатор нового вызова: буква части и номер; внутри чужого запроса — с его цепочкой."""
    own = f"{LETTERS.get(part, '?')}{number}"
    chain = _req.get()
    return f"{chain}>{own}" if chain else own


@contextlib.contextmanager
def request(rid: str) -> Iterator[None]:
    """Обработка запроса: всё, что пишется в журнал внутри, несёт его идентификатор."""
    token = _req.set(rid)
    try:
        yield
    finally:
        _req.reset(token)


class RequestFilter(logging.Filter):
    """Добавляет записи поле `req` (` req=b17` или пусто) — для формата `%(message)s%(req)s`."""

    def filter(self, record: logging.LogRecord) -> bool:
        rid = _req.get()
        record.req = f" req={rid}" if rid else ""
        return True


class Sparse:
    """Строки журнала не чаще раза в `every` секунд на вид события.

    Сосед, который плодит соединения или отказы, журнал не затопит: одинаковое
    пишется раз за срок, пропущенное считается и называется в следующей строке
    того же вида. `kind` — вид события из своего кода, не с провода: видов
    конечное число."""

    def __init__(self, logger: logging.Logger, every: float = 60.0) -> None:
        self._logger: Final = logger
        self._every: Final = every
        self._said: dict[str, tuple[int, float]] = {}
        self._lock: Final = threading.Lock()

    def say(self, kind: str, level: int, text: str, *args: object) -> bool:
        """Записать строку, если вид за срок ещё не звучал; иначе — посчитать."""
        now = time.monotonic()
        with self._lock:
            count, since = self._said.get(kind, (0, float("-inf")))
            if now - since < self._every:
                self._said[kind] = (count + 1, since)
                return False
            self._said[kind] = (0, now)
        self._logger.log(level, text + (f" (с прошлой такой строки ещё {count})" if count else ""), *args)
        return True
