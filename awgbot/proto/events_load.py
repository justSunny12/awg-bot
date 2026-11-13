"""events_load.py — загрузчик каталога событий (`events.toml`).

Каталог — данные: у каждого имени события записано, кому его можно сказать,
насколько оно срочно, сколько живёт, что замещает, что ограничивает повтор и
из каких полей состоит. Решения эти не принимаются в месте выпуска: модуль
называет событие и поля, остальное читается отсюда.

Формат проверяется при загрузке целиком, как у реестра владения: неизвестное
поле записи, роль, тип поля, подстановка не из полей — `EventsError` с местом
(имя записи и поле). Имена и перечни вариантов здесь те же, что в `events.py`:
тот файл — производное от каталога для импортёров, которым нужны только
константы; этот модуль читает файл и при импорте `events.py` не нужен.

Запись (все поля, кроме отмеченных, необязательны):

    [evt_gateway_restore_failed]
    side      = "server"            # только у области gateway и там обязательно
    variants  = ["not_release", "github_down"]
    audience  = ["admin"]           # роли адресатов; место выпуска может сузить, не расширить
    urgency   = "normal"            # critical | normal | silent
    ttl       = "24h"               # "<N>m|h|d" | "until:<поле moment>" | "day" | "none"; пусто — по срочности
                                    # (поле срока необязательное и его нет — сутки)
    thread    = "gateway_restore:{slot}"   # нить замещения: шаблон ключа из полей
    clears    = false               # событие — отбой своей нити
    dedup     = "{slot}:{version}"  # «один раз на расхождение»: шаблон ключа из полей
    once      = "state:<ключ>"      # «сказано» держит ключ состояния владельца
    escalate  = "mail:15m"          # письмом, если никто не подтвердил за срок
    mail_now  = false               # письмом сразу при сетевом отказе канала
    actions   = ["open:slot"]       # смысловые кнопки
    after_ack = "fleet.rolled_told" # действие агента после доставки
    after_fail = "fleet.rolled_told" # действие агента, когда адресату не доставить (канал отказал не по сети)
    digest    = "gateway"           # группа сводки после простоя; пусто — область
    stage     = 0                   # выпуск появится на этапе N; 0 — выпускается
    renamed_from = []               # прежние имена события

    [evt_gateway_restore_failed.fields]            # закрытая схема: имя = тип; "тип?" — поле необязательное
    slot = "slot"

    [evt_gateway_restore_failed.variant.github_down]   # уточнения варианта
    urgency = "silent"              # audience, urgency, ttl, escalate, mail_now, actions
    fields  = { host = "str" }      # поля сверх общих

    [evt_gateway_restore_failed.sample]             # образец сверх умолчаний типов
    gateway = "Шлюз"

Запись без `audience` — неполная: имя заведено, решения ещё не записаны.
Выпускать такое событие нельзя (`Resolved.audience` пуст).
"""
from __future__ import annotations

import functools
import json
import re
import tomllib
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Final, Literal, Mapping

from awgbot.proto.events import AREAS
from awgbot.proto.events_types import fits, item_of, known_type, optional, sample_of

PATH: Final[Path] = Path(__file__).with_name("events.toml")

KIND_MAX: Final = 48
ROLES: Final = ("admin", "peer_admin", "user", "holder")
URGENCY: Final = ("critical", "normal", "silent")
SIDES: Final = ("server", "gateway")
SIDED_AREA: Final = "gateway"
# глаголы смысловых кнопок
VERBS: Final = ("open", "do")

RECORD_FIELDS: Final = frozenset({
    "side", "variants", "audience", "urgency", "ttl", "thread", "clears", "dedup", "once", "escalate", "mail_now",
    "actions", "after_ack", "after_fail", "digest", "stage", "renamed_from", "fields", "variant", "sample"})
VARIANT_FIELDS: Final = frozenset({"audience", "urgency", "ttl", "escalate", "mail_now", "actions", "fields"})

# срок жизни, если в записи пусто
DEFAULT_TTL: Final[Mapping[str, str]] = {"critical": "24h", "normal": "6h", "silent": "day"}

_KIND: Final = re.compile(r"evt_[a-z][A-Za-z]*(_[a-z0-9]+)+")
_VARIANT: Final = re.compile(r"[a-z0-9_]+")
_FIELD: Final = re.compile(r"[a-z][a-z0-9_]*")
_SPAN: Final = re.compile(r"([1-9][0-9]*)([mhd])")
_HOLE: Final = re.compile(r"\{([^{}]*)\}")
_ACTION: Final = re.compile(r"([a-z]+):([a-z][a-z0-9_]*)")
_AFTER: Final = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
_DIGEST: Final = re.compile(r"[a-z][A-Za-z]*")
_ONCE: Final = re.compile(r"state:([a-z][a-zA-Z0-9_]*)")
_UNITS: Final[Mapping[str, str]] = {"m": "minutes", "h": "hours", "d": "days"}
VARIANT_HOLE: Final = "variant"                       # подстановка шаблона ключа: вариант события


class EventsError(ValueError):
    """Запись каталога не по формату; в тексте — имя записи и поле."""


# ── разобранные части записи ─────────────────────────────────────────────────

@dataclass(frozen=True)
class Ttl:
    """Срок жизни: `span` — длительность от выпуска, `until` — до момента из поля
    `field`, `day` — до конца суток выпуска, `none` — не протухает."""

    kind: Literal["span", "until", "day", "none"]
    span: timedelta = timedelta(0)
    field: str = ""


@dataclass(frozen=True)
class Template:
    """Шаблон ключа (`thread`, `dedup`): текст с подстановками `{поле}`."""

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
    side: str                                         # server | gateway; у прочих областей пусто
    audience: tuple[str, ...]                         # пусто — запись неполная, выпускать нельзя
    urgency: str
    ttl: Ttl
    thread: Template | None
    clears: bool
    dedup: Template | None
    once: str                                         # ключ состояния владельца; пусто — нет
    escalate: timedelta | None
    mail_now: bool
    actions: tuple[str, ...]
    after_ack: str
    after_fail: str                                   # действие агента, когда адресату не доставить; пусто — нет
    digest: str
    stage: int
    fields: Mapping[str, str]

    @property
    def name(self) -> str:
        return f"{self.kind}.{self.variant}" if self.variant else self.kind


@dataclass(frozen=True)
class Record:
    """Запись каталога: имя, варианты и решения по каждому."""

    kind: str
    variants: tuple[str, ...]
    complete: bool                                    # адресаты записаны
    renamed_from: tuple[str, ...]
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

    def sample(self, variant: str = "") -> dict[str, object]:
        """Образец полей варианта: умолчание по типу, поверх — образец записи."""
        fields = self.resolved(variant).fields
        return {name: self._sample[name] if name in self._sample else sample_of(kind) for name, kind in fields.items()}


# ── разбор ───────────────────────────────────────────────────────────────────

def _bad(kind: str, where: str, what: str) -> EventsError:
    return EventsError(f"{kind}: {where}: {what}")


def _span(text: str) -> timedelta | None:
    found = _SPAN.fullmatch(text)
    if found is None:
        return None
    return timedelta(**{_UNITS[found.group(2)]: int(found.group(1))})


def _ttl(kind: str, text: str, urgency: str, fields: Mapping[str, str], where: str) -> Ttl:
    text = text or DEFAULT_TTL[urgency]
    if text == "day":
        return Ttl("day")
    if text == "none":
        return Ttl("none")
    if text.startswith("until:"):
        name = text[len("until:"):]
        if fields.get(name) not in ("moment", "moment?"):       # необязательного нет — срок по умолчанию
            raise _bad(kind, where, f"срок до поля {name!r}, а поля типа moment с таким именем нет")
        return Ttl("until", field=name)
    span = _span(text)
    if span is None:
        raise _bad(kind, where, f"срок {text!r} не по форме")
    return Ttl("span", span=span)


def _template(kind: str, text: str, fields: Mapping[str, str], where: str, *,
              may_miss: bool = False) -> Template | None:
    """`may_miss` — подстановкой может быть необязательное поле (нить); у склейки (`dedup`) — нет:
    ключ «один раз» из поля, которого может не быть, склеил бы разное."""
    if not text:
        return None
    holes = tuple(_HOLE.findall(text))
    if "{" in _HOLE.sub("", text) or "}" in _HOLE.sub("", text):
        raise _bad(kind, where, f"шаблон {text!r} не по форме")
    for name in holes:
        if name == VARIANT_HOLE:
            continue
        if name not in fields:
            raise _bad(kind, where, f"подстановки {name!r} нет среди полей")
        if item_of(fields[name]) is not None or (optional(fields[name]) and not may_miss):
            raise _bad(kind, where, f"подстановка {name!r} — список или необязательное поле, в ключ не идёт")
    return Template(text, holes)


def _strings(kind: str, raw: object, where: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or any(not isinstance(v, str) for v in raw):
        raise _bad(kind, where, "нужен перечень строк")
    if len(set(raw)) != len(raw):
        raise _bad(kind, where, "значение названо дважды")
    return tuple(raw)


def _typed(kind: str, raw: Mapping[str, Any], name: str, want: type, default: Any, where: str) -> Any:
    value = raw.get(name, default)
    if not isinstance(value, want) or (want is int and isinstance(value, bool)):
        raise _bad(kind, f"{where}{name}", f"нужен {want.__name__}")
    return value


def _fields(kind: str, raw: object, where: str) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise _bad(kind, where, "нужна таблица «имя = тип»")
    out: dict[str, str] = {}
    for name, typ in raw.items():
        if _FIELD.fullmatch(str(name)) is None or name == VARIANT_HOLE:
            raise _bad(kind, where, f"имя поля {name!r} не по форме")
        if not isinstance(typ, str) or not known_type(typ):
            raise _bad(kind, f"{where}.{name}", f"типа {typ!r} нет в перечне")
        out[str(name)] = typ
    return out


def _audience(kind: str, raw: object, where: str) -> tuple[str, ...]:
    roles = _strings(kind, raw, where)
    for role in roles:
        if role not in ROLES:
            raise _bad(kind, where, f"роли {role!r} нет в перечне")
    if not roles:
        raise _bad(kind, where, "перечень адресатов пуст")
    return roles


def _urgency(kind: str, raw: object, where: str) -> str:
    if raw not in URGENCY:
        raise _bad(kind, where, f"срочности {raw!r} нет в перечне")
    return str(raw)


def _escalate(kind: str, raw: object, where: str) -> timedelta | None:
    if raw == "":
        return None
    span = _span(raw[len("mail:"):]) if isinstance(raw, str) and raw.startswith("mail:") else None
    if span is None or span >= timedelta(days=1):
        raise _bad(kind, where, f"эскалация {raw!r} не по форме")
    return span


def _actions(kind: str, raw: object, where: str) -> tuple[str, ...]:
    actions = _strings(kind, raw, where)
    for action in actions:
        found = _ACTION.fullmatch(action)
        if found is None or found.group(1) not in VERBS:
            raise _bad(kind, where, f"кнопка {action!r} не по форме или её глагола нет в перечне")
    return actions


def _record(kind: str, raw: Mapping[str, Any]) -> Record:
    if _KIND.fullmatch(kind) is None or len(kind) > KIND_MAX:
        raise EventsError(f"{kind}: имя не по форме или длиннее {KIND_MAX} знаков")
    area = kind.split("_")[1]
    if area not in AREAS:
        raise EventsError(f"{kind}: области {area!r} нет в перечне")
    unknown = set(raw) - RECORD_FIELDS
    if unknown:
        raise _bad(kind, sorted(unknown)[0], "неизвестное поле записи")

    side = raw.get("side", "")
    if (area == SIDED_AREA) != bool(side) or (side and side not in SIDES):
        raise _bad(kind, "side", "сторона нужна области gateway и только ей: server | gateway")

    variants = _strings(kind, raw.get("variants", []), "variants")
    for variant in variants:
        if _VARIANT.fullmatch(variant) is None or variant == "":
            raise _bad(kind, "variants", f"вариант {variant!r} не по форме")

    fields = _fields(kind, raw.get("fields", {}), "fields")
    complete = "audience" in raw
    audience = _audience(kind, raw["audience"], "audience") if complete else ()
    urgency = _urgency(kind, raw.get("urgency", "normal"), "urgency")
    clears = _typed(kind, raw, "clears", bool, False, "")
    mail_now = _typed(kind, raw, "mail_now", bool, False, "")
    stage = _typed(kind, raw, "stage", int, 0, "")
    if stage < 0:
        raise _bad(kind, "stage", "этап не может быть отрицательным")
    once = _typed(kind, raw, "once", str, "", "")
    found = _ONCE.fullmatch(once) if once else None
    if once and found is None:
        raise _bad(kind, "once", f"отметка {once!r} не по форме state:<ключ>")
    after_ack = _typed(kind, raw, "after_ack", str, "", "")
    if after_ack and _AFTER.fullmatch(after_ack) is None:
        raise _bad(kind, "after_ack", f"имя действия {after_ack!r} не по форме")
    after_fail = _typed(kind, raw, "after_fail", str, "", "")
    if after_fail and _AFTER.fullmatch(after_fail) is None:
        raise _bad(kind, "after_fail", f"имя действия {after_fail!r} не по форме")
    digest = _typed(kind, raw, "digest", str, "", "") or area
    if _DIGEST.fullmatch(digest) is None:
        raise _bad(kind, "digest", f"группа сводки {digest!r} не по форме")
    renamed = _strings(kind, raw.get("renamed_from", []), "renamed_from")
    for former in renamed:
        if _KIND.fullmatch(former) is None:
            raise _bad(kind, "renamed_from", f"прежнее имя {former!r} не по форме")

    thread_text = _typed(kind, raw, "thread", str, "", "")
    dedup_text = _typed(kind, raw, "dedup", str, "", "")
    if clears and not thread_text:
        raise _bad(kind, "clears", "отбой без нити")
    base = Resolved(
        kind=kind, variant="", area=area, side=str(side), audience=audience, urgency=urgency,
        ttl=_ttl(kind, _typed(kind, raw, "ttl", str, "", ""), urgency, fields, "ttl"),
        thread=_template(kind, thread_text, fields, "thread", may_miss=True), clears=clears,
        dedup=_template(kind, dedup_text, fields, "dedup"), once=found.group(1) if found else "",
        escalate=_escalate(kind, raw.get("escalate", ""), "escalate"), mail_now=mail_now,
        actions=_actions(kind, raw.get("actions", []), "actions"), after_ack=after_ack,
        after_fail=after_fail, digest=digest, stage=stage, fields=fields)

    overrides = raw.get("variant", {})
    if not isinstance(overrides, Mapping):
        raise _bad(kind, "variant", "нужна таблица уточнений по вариантам")
    resolved: dict[str, Resolved] = {"": base}
    for variant in variants:
        over = overrides.get(variant, {})
        where = f"variant.{variant}"
        if not isinstance(over, Mapping):
            raise _bad(kind, where, "нужна таблица")
        extra = set(over) - VARIANT_FIELDS
        if extra:
            raise _bad(kind, f"{where}.{sorted(extra)[0]}", "это поле у варианта не уточняется")
        own = dict(fields)
        for name, typ in _fields(kind, over.get("fields", {}), f"{where}.fields").items():
            if name in own and own[name] != typ:
                raise _bad(kind, f"{where}.fields.{name}", "поле уже есть в общей схеме с другим типом")
            own[name] = typ
        v_urgency = _urgency(kind, over["urgency"], f"{where}.urgency") if "urgency" in over else urgency
        if "ttl" in over:
            ttl = _ttl(kind, _typed(kind, over, "ttl", str, "", f"{where}."), v_urgency, own, f"{where}.ttl")
        elif raw.get("ttl", ""):
            ttl = base.ttl
        else:
            ttl = _ttl(kind, "", v_urgency, own, f"{where}.ttl")
        resolved[variant] = Resolved(
            kind=kind, variant=variant, area=area, side=str(side),
            audience=_audience(kind, over["audience"], f"{where}.audience") if "audience" in over else audience,
            urgency=v_urgency, ttl=ttl,
            thread=_template(kind, thread_text, own, "thread", may_miss=True), clears=clears,
            dedup=_template(kind, dedup_text, own, "dedup"), once=base.once,
            escalate=_escalate(kind, over["escalate"], f"{where}.escalate") if "escalate" in over else base.escalate,
            mail_now=_typed(kind, over, "mail_now", bool, mail_now, f"{where}."),
            actions=_actions(kind, over["actions"], f"{where}.actions") if "actions" in over else base.actions,
            after_ack=after_ack, after_fail=after_fail, digest=digest, stage=stage, fields=own)
    stray = set(overrides) - set(variants)
    if stray:
        raise _bad(kind, f"variant.{sorted(stray)[0]}", "уточнение варианта, которого нет в перечне")

    sample = raw.get("sample", {})
    if not isinstance(sample, Mapping):
        raise _bad(kind, "sample", "нужна таблица «поле = значение»")
    every = {name: typ for one in resolved.values() for name, typ in one.fields.items()}
    for name, value in sample.items():
        if name not in every:
            raise _bad(kind, f"sample.{name}", "такого поля в схеме нет")
        if not fits(every[name], value):
            raise _bad(kind, f"sample.{name}", f"значение не типа {every[name]}")
    return Record(kind=kind, variants=variants, complete=complete, renamed_from=renamed,
                  _resolved=resolved, _sample=dict(sample))


def parse(text: str) -> dict[str, Record]:
    """Каталог из текста файла. Порядок записей — порядок файла."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise EventsError(f"каталог событий не разобран: {e}") from None
    out: dict[str, Record] = {}
    for kind, body in raw.items():
        if not isinstance(body, Mapping):
            raise EventsError(f"{kind}: запись — не таблица")
        out[kind] = _record(kind, body)
    former: dict[str, str] = {}
    for kind, record in out.items():
        for name in record.renamed_from:
            if name in out:
                raise EventsError(f"{kind}: renamed_from: имя {name!r} всё ещё записано в каталоге")
            if name in former:
                raise EventsError(f"{kind}: renamed_from: имя {name!r} уже названо прежним у {former[name]}")
            former[name] = kind
    return out


@functools.lru_cache(maxsize=4)
def _load(path: str) -> Mapping[str, Record]:
    return parse(Path(path).read_text(encoding="utf-8"))


def load(path: Path | str = PATH) -> Mapping[str, Record]:
    """Каталог из файла; читается один раз на процесс."""
    return _load(str(path))


def catalog() -> Mapping[str, Record]:
    """Каталог поставки."""
    return load(PATH)


# ── проверка события ─────────────────────────────────────────────────────────

def check_fields(resolved: Resolved, fields: Mapping[str, object]) -> str | None:
    """Чем поля события не по схеме варианта; `None` — по схеме. Слово называет
    поле: значения в него не попадают (в журнал оно идёт как есть)."""
    for name in fields:
        if name not in resolved.fields:
            return f"лишнее поле {name}"
    for name, kind in resolved.fields.items():
        if name not in fields:
            if optional(kind):
                continue
            return f"нет поля {name}"
        if not fits(kind, fields[name]):
            return f"поле {name} не типа {kind}"
    try:
        json.dumps(fields, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return "поля не сериализуются"
    return None
