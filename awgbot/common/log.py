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
