"""events_records.py — разобранная запись каталога событий: что читают очередь, показ и сторожа.

Разбирает файл `events_load.py`; здесь только формы записи и проверка полей выпуска по схеме
(одна на очередь ядра и сторожей шаблонов).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Final, Literal, Mapping

from awgbot.proto.events_types import fits, optional, sample_of

_HOLE: Final = re.compile(r"\{([^{}]*)\}")
FIELDS_MAX: Final = 64_000                            # поля записи очереди (JSON): длиннее — чтение пачки ломается
KIND_MAX: Final = 48                                  # знаков имени события и сигнала
VARIANT_MAX: Final = 48                               # знаков варианта
_KIND: Final = re.compile(r"evt_[a-z][A-Za-z0-9]*(_[a-z0-9]+)+")
_VARIANT: Final = re.compile(r"[a-z0-9_]+")
VARIANT_HOLE: Final = "variant"                       # подстановка шаблона ключа: вариант события


class EventsError(ValueError):
    """Запись каталога не по формату; в тексте — имя записи и поле."""


# ── разобранные части записи ─────────────────────────────────────────────────

@dataclass(frozen=True)
class Ttl:
    """Срок жизни: `span` — длительность от выпуска, `until` — до момента из обязательного поля
    `field`, `none` — не протухает."""

    kind: Literal["span", "until", "none"]
    span: timedelta = timedelta(0)
    field: str = ""


@dataclass(frozen=True)
class Template:
    """Шаблон ключа (`thread`, `dedup`, `live`): текст с подстановками `{поле}`."""

    text: str
    holes: tuple[str, ...]

    @property
    def family(self) -> str:
        """Имя нити — текст до первого двоеточия: по нему находят события одной нити."""
        return self.text.split(":", 1)[0]

    def key(self, fields: Mapping[str, object], variant: str = "") -> str:
        """Ключ по полям события. У поля-ссылки в ключ идёт номер; необязательного поля в
        событии нет — на его месте пусто (нить: событие без устройства и событие об устройстве —
        разные ключи одного семейства)."""
        def put(found: re.Match[str]) -> str:
            name = found.group(1)
            if name == VARIANT_HOLE:
                return variant
            value = fields.get(name)
            if value is None:
                return ""
            return str(value["id"]) if isinstance(value, Mapping) else str(value)
        return _HOLE.sub(put, self.text)


@dataclass(frozen=True)
class Resolved:
    """Запись события в одном варианте: общие решения с уточнениями варианта."""

    kind: str
    variant: str
    area: str
    owner: str                                        # «agent.<модуль>»
    side: str                                         # server | gateway; у прочих областей пусто или server
    audience: tuple[str, ...]
    urgency: str
    ttl: Ttl
    thread: Template | None
    clears: bool
    dedup: Template | None
    once: str                                         # «<модуль>.<имя>» отметки владельца; пусто — нет
    escalate: timedelta | None
    mail_now: bool
    mail_always: bool
    live: Template | None                             # ключ обновляемого сообщения; нет — новым сообщением
    live_end: bool
    actions: tuple[str, ...]
    after_ack: str
    after_fail: str                                   # действие владельца, когда адресату не доставить; пусто — нет
    digest: str
    fields: Mapping[str, str]

    @property
    def name(self) -> str:
        return f"{self.kind}.{self.variant}" if self.variant else self.kind

    @property
    def by_mail(self) -> bool:
        """Событие вправе уйти письмом администратору: эскалация, письмо «сразу» или «всегда»."""
        return self.escalate is not None or self.mail_now or self.mail_always


@dataclass(frozen=True)
class Record:
    """Запись события: имя, владелец, варианты и решения по каждому."""

    kind: str
    owner: str
    variants: tuple[str, ...]
    _resolved: Mapping[str, Resolved] = field(repr=False)
    _sample: Mapping[str, object] = field(repr=False)

    @property
    def area(self) -> str:
        return self._resolved[""].area

    @property
    def side(self) -> str:
        return self._resolved[""].side

    def resolved(self, variant: str = "") -> Resolved:
        """Решения варианта. У события с вариантами пустой вариант — общая часть
        записи (выпускать его нельзя — это проверяет выпуск, а не каталог)."""
        try:
            return self._resolved[variant]
        except KeyError:
            raise EventsError(f"{self.kind}: варианта {variant!r} нет в перечне") from None

    @property
    def own_sample(self) -> Mapping[str, object]:
        """Образец, как записан в каталоге (без умолчаний видов)."""
        return self._sample

    def sample(self, variant: str = "") -> dict[str, object]:
        """Образец полей варианта: умолчание по виду, поверх — образец записи."""
        fields = self.resolved(variant).fields
        return {name: self._sample[name] if name in self._sample else sample_of(kind) for name, kind in fields.items()}


@dataclass(frozen=True)
class Signal:
    """Запись сигнала: имя, владелец и закрытая схема полей."""

    name: str
    owner: str
    fields: Mapping[str, str]

    @property
    def area(self) -> str:
        return self.name.split("_")[1]


@dataclass(frozen=True)
class Catalog:
    """Каталог целиком: события и сигналы, по порядку файла."""

    events: Mapping[str, Record]
    signals: Mapping[str, Signal]


def module_of(owner: str) -> str:
    """Имя модуля владельца на проводе: «agent.updates» → «updates»."""
    return owner.split(".", 1)[1] if owner.startswith("agent.") else owner


# ── проверка выпуска ─────────────────────────────────────────────────────────

def field_problem(schema: Mapping[str, str], fields: Mapping[str, object]) -> str | None:
    """Чем поля не по схеме; `None` — по схеме. Слово называет поле: значения в него не
    попадают (в журнал оно идёт как есть)."""
    for name in fields:
        if name not in schema:
            return f"лишнее поле {name}"
    for name, kind in schema.items():
        if name not in fields:
            if optional(kind):
                continue
            return f"нет поля {name}"
        if not fits(kind, fields[name]):
            return f"поле {name} не вида {kind}"
    try:
        text = json.dumps(fields, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return "поля не сериализуются"
    if len(text) > FIELDS_MAX:
        return "поля длиннее предела"
    return None


def check_fields(resolved: Resolved, fields: Mapping[str, object]) -> str | None:
    """Чем поля события не по схеме варианта; `None` — по схеме."""
    return field_problem(resolved.fields, fields)


def well_formed(kind: str, variant: str = "") -> bool:
    """Имя события и вариант по форме каталога (имя — не длиннее `KIND_MAX`, вариант — пустой либо не длиннее
    `VARIANT_MAX`): то, что пришло с другого хоста, сверяется с этим до записи, а есть ли такая запись — уже
    сверка выпуска. Форма одна для каталога, очереди и провода шлюза."""
    if _KIND.fullmatch(kind) is None or len(kind) > KIND_MAX:
        return False
    return variant_formed(variant)


def variant_formed(variant: str) -> bool:
    """Вариант события по форме каталога: пустой либо не длиннее `VARIANT_MAX` (`well_formed`)."""
    return not variant or (_VARIANT.fullmatch(variant) is not None and len(variant) <= VARIANT_MAX)


__all__ = ["Catalog", "EventsError", "FIELDS_MAX", "KIND_MAX", "Record", "Resolved", "Signal", "Template", "Ttl",
           "VARIANT_HOLE", "VARIANT_MAX", "check_fields", "field_problem", "module_of", "variant_formed", "well_formed"]
