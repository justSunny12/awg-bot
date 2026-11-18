"""Сбор выпущенных событий и сигналов модуля и их сверка с каталогом `awgbot/proto/events.toml`.

`EventLog(owner)` — объект на месте `Base.events` (протокол `kernel.events.Emitter`). Каждый
выпуск сверяется с записью каталога, как обещает шапка каталога:

- имя есть в каталоге и записано за этим модулем (`owner`: «agent.<модуль>»);
- вариант — из перечня записи (нет перечня — только пустой);
- поля — ровно схема записи и варианта: обязательные названы, лишних нет, значение каждого — по
  своему виду (`proto.events_types.fits`); необязательное поле со значением `None` считается
  неназванным;
- адресаты — только роли `audience` записи (варианта), кнопки — только из `actions`.

Не по каталогу — в строгом режиме (по умолчанию, как `Base.strict` в тестах) `EmitError` на месте
выпуска; иначе — запись в `flaws`. Выпуск в транзакции ложится в журнал только после её коммита
(`Kernel.after_commit`: откат — события нет), вне транзакции — сразу. Сигналы — так же.

    log = EventLog("updates", kernel=kernel)
    …
    assert log.kinds() == [("evt_softwareUpdate_fleet_progress", "started")]
"""
from __future__ import annotations

import functools
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

import awgbot.proto as _proto
from awgbot.agent.kernel.events import EmitError
from awgbot.proto import events_types
from awgbot.proto.eventq import To

CATALOG_PATH = Path(_proto.__file__).with_name("events.toml")
UPGRADE42 = "upgrade42"                 # переходный пакет: владелец записей — часть целиком


def owner_of(module: str) -> str:
    """Владелец записей каталога для модуля с этим именем на проводе."""
    return UPGRADE42 if module == UPGRADE42 else f"agent.{module}"


class Catalog:
    """Каталог событий и сигналов как данные (без загрузчика продукта: только то, что сверяет
    обвязка — владелец, варианты, поля, адресаты, кнопки)."""

    def __init__(self, records: Mapping[str, Mapping[str, Any]]) -> None:
        self._records = records

    @classmethod
    def parse(cls, text: str) -> "Catalog":
        return cls(tomllib.loads(text))

    def names(self) -> tuple[str, ...]:
        return tuple(self._records)

    def has(self, name: str) -> bool:
        return name in self._records

    def owner(self, name: str) -> str:
        return str(self._records[name].get("owner", ""))

    def variants(self, name: str) -> tuple[str, ...]:
        return tuple(self._records[name].get("variants", ())) or ("",)

    def _variant(self, name: str, variant: str) -> Mapping[str, Any]:
        found: Mapping[str, Any] = self._records[name].get("variant", {}).get(variant, {})
        return found

    def fields(self, name: str, variant: str = "") -> dict[str, str]:
        """Схема полей: общие записи и уточнения варианта."""
        out = dict(self._records[name].get("fields", {}))
        out.update(self._variant(name, variant).get("fields", {}))
        return out

    def audience(self, name: str, variant: str = "") -> tuple[str, ...]:
        refined = self._variant(name, variant).get("audience")
        return tuple(refined if refined is not None else self._records[name].get("audience", ()))

    def actions(self, name: str, variant: str = "") -> tuple[str, ...]:
        refined = self._variant(name, variant).get("actions")
        return tuple(refined if refined is not None else self._records[name].get("actions", ()))


@functools.lru_cache(maxsize=1)
def shipped() -> Catalog:
    """Каталог поставки."""
    return Catalog.parse(CATALOG_PATH.read_text(encoding="utf-8"))


def field_problems(catalog: Catalog, name: str, variant: str, fields: Mapping[str, object]) -> list[str]:
    """Чем поля не по схеме записи: имена полей и что не так; пусто — по схеме."""
    schema = catalog.fields(name, variant)
    out: list[str] = []
    for key in fields:
        if key not in schema:
            out.append(f"{key}: поля нет в схеме")
    for key, kind in schema.items():
        value = fields.get(key)
        if value is None:
            if not events_types.optional(kind):
                out.append(f"{key}: обязательное поле не названо")
            continue
        if not events_types.fits(kind, value):
            out.append(f"{key}: значение {value!r} не вида {kind}")
    return out


@dataclass(frozen=True)
class Emitted:
    """Выпущенное событие, как его назвал модуль; `to` — адресаты, как их поймёт очередь ядра (не
    названы — администратор)."""
    kind: str
    variant: str
    fields: Mapping[str, object]
    to: tuple[To, ...] = ()
    quiet: bool = False
    actions: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Signalled:
    name: str
    fields: Mapping[str, object] = field(default_factory=dict)


class _After(Protocol):
    def after_commit(self, fn: Callable[[], None]) -> None: ...


class EventLog:
    """Подставной `Emitter` модуля: сверяет выпуск с каталогом и копит выпущенное."""

    def __init__(self, module: str, *, kernel: _After | None = None, strict: bool = True,
                 catalog: Catalog | None = None) -> None:
        self.module = module
        self.owner = owner_of(module)            # ядро — «kernel»: замечания при запуске, журнал действий
        self._kernel = kernel
        self._strict = strict
        self._catalog = catalog or shipped()
        self.emitted: list[Emitted] = []
        self.signalled: list[Signalled] = []
        self.withdrawn: list[tuple[str, To | None]] = []
        self.flaws: list[str] = []
        self.withdraw_answer = 0                 # что ответит `withdraw` (сколько снято)
        self._seq = 0

    # ── Emitter ──────────────────────────────────────────────────────────────
    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None, *,
             to: Sequence[To] | None = None, quiet: bool = False,
             actions: Sequence[str] | None = None) -> tuple[int, ...]:
        named = dict(fields or {})
        targets = tuple(to) if to is not None else (To("admin"),)
        self._check(self._event_problems(kind, variant, named, targets, actions), f"{kind}.{variant}")
        # адресаты — как их поймёт очередь ядра: не названы — администратор (договор `Emitter.emit`)
        item = Emitted(kind, variant, named, targets, quiet, tuple(actions) if actions is not None else None)
        self._land(lambda: self.emitted.append(item))
        numbers = tuple(range(self._seq + 1, self._seq + 1 + len(targets)))
        self._seq += len(targets)
        return numbers

    def withdraw(self, thread: str, to: To | None = None) -> int:
        self.withdrawn.append((thread, to))
        return self.withdraw_answer

    def signal(self, name: str, fields: Mapping[str, object] | None = None) -> None:
        named = dict(fields or {})
        self._check(self._signal_problems(name, named), name)
        item = Signalled(name, named)
        self._land(lambda: self.signalled.append(item))

    # ── чтения теста ─────────────────────────────────────────────────────────
    def kinds(self) -> list[tuple[str, str]]:
        """Выпущенные пары «имя, вариант» по порядку."""
        return [(e.kind, e.variant) for e in self.emitted]

    def of(self, kind: str) -> list[Emitted]:
        return [e for e in self.emitted if e.kind == kind]

    def signals(self) -> list[str]:
        return [s.name for s in self.signalled]

    def clear(self) -> None:
        self.emitted.clear()
        self.signalled.clear()
        self.withdrawn.clear()
        self.flaws.clear()

    # ── сверка ───────────────────────────────────────────────────────────────
    def _event_problems(self, kind: str, variant: str, fields: Mapping[str, object], to: tuple[To, ...],
                        actions: Sequence[str] | None) -> list[str]:
        cat = self._catalog
        if not kind.startswith("evt_") or not cat.has(kind):
            return [f"{kind}: события нет в каталоге"]
        out: list[str] = []
        if cat.owner(kind) != self.owner:
            out.append(f"{kind}: запись каталога за {cat.owner(kind)!r}, выпускает {self.owner!r}")
        if variant not in cat.variants(kind):
            return out + [f"{kind}: варианта {variant!r} нет (есть {list(cat.variants(kind))})"]
        out += [f"{kind}.{p}" for p in field_problems(cat, kind, variant, fields)]
        audience = cat.audience(kind, variant)
        out += [f"{kind}: адресат {t.role!r} вне audience {list(audience)}" for t in to if t.role not in audience]
        allowed = cat.actions(kind, variant)
        out += [f"{kind}: кнопки {a!r} нет в actions {list(allowed)}" for a in (actions or ()) if a not in allowed]
        return out

    def _signal_problems(self, name: str, fields: Mapping[str, object]) -> list[str]:
        cat = self._catalog
        if not name.startswith("sig_") or not cat.has(name):
            return [f"{name}: сигнала нет в каталоге"]
        out: list[str] = []
        if cat.owner(name) != self.owner:
            out.append(f"{name}: запись каталога за {cat.owner(name)!r}, называет {self.owner!r}")
        return out + [f"{name}.{p}" for p in field_problems(cat, name, "", fields)]

    def _check(self, problems: list[str], what: str) -> None:
        if not problems:
            return
        if self._strict:
            raise EmitError(f"{what} не по каталогу: " + "; ".join(problems))
        self.flaws.extend(problems)

    def _land(self, fn: Callable[[], None]) -> None:
        if self._kernel is None:
            fn()
        else:
            self._kernel.after_commit(fn)


__all__ = ["CATALOG_PATH", "Catalog", "EventLog", "Emitted", "Signalled", "field_problems", "owner_of", "shipped"]
