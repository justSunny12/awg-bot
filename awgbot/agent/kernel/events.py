"""events.py — выпуск событий: договор и заглушка.

Событие — машинная запись «что случилось»: имя (`kind`), вариант из закрытого
списка этого имени и поля. Текста в нём нет. Модули зовут `emit` уже сейчас,
чтобы место выпуска не пришлось искать заново; каталог событий, адресаты,
очередь и доставка придут позже — тогда вместо заглушки встанет настоящий
выпуск, а вызовы в модулях останутся.

Заглушка пишет строку в журнал процесса и считает выпущенное — по счёту тесты
проверяют проводку. Ни таблиц, ни доставки у неё нет.
"""
from __future__ import annotations

import logging
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Final, Mapping, Protocol

log = logging.getLogger("awgbot.kernel.events")

KIND_MAX: Final = 48
# имя — `evt_<область>_<объект>_<факт>`: имя обязано читаться без справочника, номеров в нём нет
_KIND: Final = re.compile(r"evt_[a-z][A-Za-z]*(_[a-z0-9]+)+")
_VARIANT: Final = re.compile(r"[a-z0-9_]*")
_FIELD: Final = re.compile(r"[a-z][a-z0-9_]*")


class Emitter(Protocol):
    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None) -> None:
        """Выпустить событие `kind` в варианте `variant` (у события без
        вариантов — пустая строка) с полями `fields`."""


@dataclass(frozen=True)
class Emitted:
    """Выпущенное событие, как его запомнила заглушка."""
    kind: str
    variant: str = ""
    fields: Mapping[str, object] = field(default_factory=dict)

    @property
    def name(self) -> str:
        """Запись для журнала и тестов: `kind` или `kind.variant`."""
        return f"{self.kind}.{self.variant}" if self.variant else self.kind


def shape_problem(kind: str, variant: str, fields: Mapping[str, object]) -> str | None:
    """Чем событие не по форме; `None` — по форме. Каталога ещё нет, поэтому
    сверяется только написание: имя, вариант, имена полей."""
    if len(kind) > KIND_MAX or _KIND.fullmatch(kind) is None:
        return "имя"
    if _VARIANT.fullmatch(variant) is None:
        return "вариант"
    if any(not isinstance(k, str) or _FIELD.fullmatch(k) is None for k in fields):
        return "поля"
    return None


class LogEmitter:
    """Заглушка выпуска: строка в журнал и счёт.

    Событие не по форме в работе не пропадает молча и такт не роняет — строка
    ошибки в журнале и запись в `rejected`; со `strict=True` (тесты) — отказ
    на месте выпуска."""

    def __init__(self, *, strict: bool = False) -> None:
        self._strict: Final = strict
        self._lock: Final = threading.Lock()
        self._seen: list[Emitted] = []
        self._rejected: list[Emitted] = []

    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None) -> None:
        event = Emitted(kind, variant, dict(fields or {}))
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
