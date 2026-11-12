"""log.py — договор выпуска событий и выпуск без очереди.

Событие — машинная запись «что случилось»: имя (`kind`), вариант из закрытого
списка этого имени, адресаты и поля. Текста в нём нет. Модуль получает
выпуск конструктором и зовёт `emit`; настоящий выпуск — очередь агента
(`queue.Events`).

`LogEmitter` — выпуск без базы: строка в журнал процесса и счёт выпущенного.
Он стоит там, где очереди нет (стенд модуля в тестах, инструмент без базы
агента), и сверяет только написание.
"""
from __future__ import annotations

import logging
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Final, Mapping, Protocol, Sequence

from .items import To

log = logging.getLogger("awgbot.kernel.events")

KIND_MAX: Final = 48
# имя — `evt_<область>_<объект>_<факт>`: имя обязано читаться без справочника, номеров в нём нет
_KIND: Final = re.compile(r"evt_[a-z][A-Za-z]*(_[a-z0-9]+)+")
_VARIANT: Final = re.compile(r"[a-z0-9_]*")
_FIELD: Final = re.compile(r"[a-z][a-z0-9_]*")


class Emitter(Protocol):
    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None, *,
             to: Sequence[To] | None = None, quiet: bool = False,
             actions: Sequence[str] | None = None) -> object:
        """Выпустить событие `kind` в варианте `variant` (у события без
        вариантов — пустая строка) с полями `fields` адресатам `to` (не названы —
        администратору); `quiet` — без звука (повтор уже сказанного); `actions` —
        оставить из допустимых кнопок только эти."""


@dataclass(frozen=True)
class Emitted:
    """Выпущенное событие, как его запомнила заглушка."""
    kind: str
    variant: str = ""
    fields: Mapping[str, object] = field(default_factory=dict)
    to: tuple[To, ...] = ()

    @property
    def name(self) -> str:
        """Запись для журнала и тестов: `kind` или `kind.variant`."""
        return f"{self.kind}.{self.variant}" if self.variant else self.kind


def shape_problem(kind: str, variant: str, fields: Mapping[str, object]) -> str | None:
    """Чем событие не по форме; `None` — по форме. Сверяется только написание:
    имя, вариант, имена полей (каталог сверяет очередь)."""
    if len(kind) > KIND_MAX or _KIND.fullmatch(kind) is None:
        return "имя"
    if _VARIANT.fullmatch(variant) is None:
        return "вариант"
    if any(not isinstance(k, str) or _FIELD.fullmatch(k) is None for k in fields):
        return "поля"
    return None


class LogEmitter:
    """Выпуск без очереди: строка в журнал и счёт.

    Событие не по форме в работе не пропадает молча и такт не роняет — строка
    ошибки в журнале и запись в `rejected`; со `strict=True` (тесты) — отказ
    на месте выпуска."""

    def __init__(self, *, strict: bool = False) -> None:
        self._strict: Final = strict
        self._lock: Final = threading.Lock()
        self._seen: list[Emitted] = []
        self._rejected: list[Emitted] = []

    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None, *,
             to: Sequence[To] | None = None, quiet: bool = False,
             actions: Sequence[str] | None = None) -> None:
        event = Emitted(kind, variant, dict(fields or {}), tuple(to or ()))
        problem = shape_problem(kind, variant, event.fields)
        if problem is not None:
            if self._strict:
                raise ValueError(f"событие {event.name!r} не по форме: {problem}")
            log.error("событие %r не по форме (%s) — не выпущено", event.name, problem)
            with self._lock:
                self._rejected.append(event)
            return
        with self._lock:
            self._seen.append(event)
        # значения полей в журнал не идут: среди них бывают имена и адреса
        log.info("событие %s (поля: %s)", event.name, ", ".join(sorted(event.fields)) or "нет")

    @property
    def seen(self) -> tuple[Emitted, ...]:
        with self._lock:
            return tuple(self._seen)

    @property
    def rejected(self) -> tuple[Emitted, ...]:
        with self._lock:
            return tuple(self._rejected)

    def counts(self) -> Counter[str]:
        """Сколько раз выпущено каждое `kind` / `kind.variant`."""
        with self._lock:
            return Counter(e.name for e in self._seen)

    def clear(self) -> None:
        with self._lock:
            self._seen.clear()
            self._rejected.clear()
