"""events_load.py — загрузчик каталога событий и сигналов (`events.toml`).

Каталог — данные: у каждого имени события записано, кто его выпускает, кому его можно
сказать, насколько оно срочно, сколько живёт, что замещает, что ограничивает повтор, какое
обновляемое сообщение правит и из каких полей состоит. Решения эти не принимаются в месте
выпуска: модуль называет событие и поля, остальное читается отсюда. Сигнал (`sig_*`) — служебная
запись клиентам интерфейса: у него только владелец и поля.

Формат записи — шапка самого `events.toml`; проверяется при загрузке целиком, как у реестра
владения: неизвестное поле записи, роль, вид поля, подстановка шаблона не из полей, поле-причина
не кодом, текст системы или составной вид в шаблоне ключа, `live_end` без `live`, действие
«после доставки» или «уже сказано» не модуля-владельца, сигнал с полями события, событие без
владельца, без адресатов или без срока жизни (`ttl`; срок до поля — только до обязательного поля вида
`moment`), письмо «всегда» (`mail_always`) у записи или варианта, чьи адресаты —
не только администратор (письмо уходит только администратору: прочим оно молча не ушло бы),
действие владельца (`after_ack`/`after_fail`) у записи или варианта со сроком не `none`
(обязательство доставить не истекает), срочное событие с нитью — не отбой — без `dedup` и `once`
(повтор копился бы: срочное вытесняет только отбой), — `EventsError` с местом (имя записи и поле). Имена и перечни
вариантов здесь те же, что в `events.py`: тот файл — производное от каталога для импортёров,
которым нужны только константы; этот модуль читает файл сам и берёт из `events.py` только
перечень областей.
"""
from __future__ import annotations

import functools
import re
import tomllib
from datetime import timedelta
from pathlib import Path
from typing import Any, Final, Mapping

from awgbot.proto.events import AREAS
from awgbot.proto.events_records import (VARIANT_HOLE, Catalog, EventsError, Record, Resolved, Signal, Template, Ttl,
                                         check_fields, field_problem, module_of)
from awgbot.proto.events_types import SIGNAL_ONLY, UNKEYED, base_of, fits, item_of, known_type, optional

PATH: Final[Path] = Path(__file__).with_name("events.toml")

KIND_MAX: Final = 48
ROLES: Final = ("admin", "user", "holder")
ADMIN: Final = "admin"
URGENCY: Final = ("critical", "normal", "silent")
SIDES: Final = ("server", "gateway")
SIDED_AREA: Final = "gateway"
VERBS: Final = ("open", "do")                         # глаголы смысловых кнопок

RECORD_FIELDS: Final = frozenset({
    "owner", "side", "variants", "audience", "urgency", "ttl", "thread", "clears", "dedup", "once", "escalate",
    "mail_now", "mail_always", "live", "live_end", "actions", "after_ack", "after_fail", "digest", "fields",
    "variant", "sample"})
VARIANT_FIELDS: Final = frozenset({"audience", "urgency", "ttl", "thread", "escalate", "mail_now", "mail_always",
                                   "actions", "live_end", "fields"})
SIGNAL_FIELDS: Final = frozenset({"owner", "fields"})

_KIND: Final = re.compile(r"evt_[a-z][A-Za-z0-9]*(_[a-z0-9]+)+")
_SIGNAL: Final = re.compile(r"sig_[a-z]+(_[a-z0-9]+)+")
_OWNER: Final = re.compile(r"agent(\.[a-z][a-z0-9_]*){1,4}")
_VARIANT: Final = re.compile(r"[a-z0-9_]+")
VARIANT_MAX: Final = 48
# семейство ключей нити и обновляемого сообщения события другой установки в очереди сервера
# (`kernel/events/items.of_source`: `gw<N>:`): семейство ключа каталога — литеральное и не такое, иначе событие
# сервера делило бы нить или обновляемое сообщение со шлюзом
_SOURCED: Final = re.compile(r"gw[0-9]+")
_FIELD: Final = re.compile(r"[a-z][a-z0-9_]*")
_REASON_FIELD: Final = re.compile(r"reason|error|why|cause|[a-z0-9_]+_why|[a-z0-9_]+_reason")
_SPAN: Final = re.compile(r"([1-9][0-9]*)([mhd])")
_HOLE_RE: Final = re.compile(r"\{([^{}]*)\}")
_ACTION: Final = re.compile(r"([a-z]+):([a-z][a-z0-9_]*)")
_NAMED: Final = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")      # «<модуль>.<имя>»
_DIGEST: Final = re.compile(r"[a-z][A-Za-z0-9]*")
_UNITS: Final[Mapping[str, str]] = {"m": "minutes", "h": "hours", "d": "days"}


# ── разбор ───────────────────────────────────────────────────────────────────

def _bad(kind: str, where: str, what: str) -> EventsError:
    return EventsError(f"{kind}: {where}: {what}")


def _span(text: str) -> timedelta | None:
    found = _SPAN.fullmatch(text)
    if found is None:
        return None
    return timedelta(**{_UNITS[found.group(2)]: int(found.group(1))})


def _ttl(kind: str, text: str, fields: Mapping[str, str], where: str) -> Ttl:
    if text == "none":
        return Ttl("none")
    if text.startswith("until:"):
        name = text[len("until:"):]
        if fields.get(name) != "moment":         # срок по необязательному полю был бы без конца, когда поля нет
            raise _bad(kind, where, f"срок до поля {name!r}, а поля вида moment с таким именем нет")
        return Ttl("until", field=name)
    span = _span(text)
    if span is None:
        raise _bad(kind, where, f"срок {text!r} не по форме")
    return Ttl("span", span=span)


def _template(kind: str, text: str, fields: Mapping[str, str], where: str, *,
              may_miss: bool = False, shared: bool = False) -> Template | None:
    """`may_miss` — подстановкой может быть необязательное поле (нить, обновляемое сообщение); у
    склейки (`dedup`) — нет: ключ «один раз» из поля, которого может не быть, склеил бы разное. `shared` — ключ
    делит пространство с ключами событий шлюза в очереди сервера (нить, обновляемое сообщение): его семейство —
    текст до первого двоеточия — без подстановок и не `gw<цифры>`, так что свой ключ не начнётся с `gw<N>:` ни при
    каких полях. «Один раз» сравнивается вместе с источником строки — ему правило не нужно."""
    if not text:
        return None
    holes = tuple(_HOLE_RE.findall(text))
    if "{" in _HOLE_RE.sub("", text) or "}" in _HOLE_RE.sub("", text):
        raise _bad(kind, where, f"шаблон {text!r} не по форме")
    family = text.split(":", 1)[0]
    if shared and ("{" in family or _SOURCED.fullmatch(family) is not None):
        raise _bad(kind, where, f"семейство шаблона {text!r} — с подстановкой или как у ключа события шлюза "
                                f"(gw<цифры>)")
    for name in holes:
        if name == VARIANT_HOLE:
            continue
        if name not in fields:
            raise _bad(kind, where, f"подстановки {name!r} нет среди полей")
        if item_of(fields[name]) is not None or (optional(fields[name]) and not may_miss):
            raise _bad(kind, where, f"подстановка {name!r} — список или необязательное поле, в ключ не идёт")
        if base_of(fields[name]) in UNKEYED:
            raise _bad(kind, where, f"подстановка {name!r} вида {base_of(fields[name])} в ключ не идёт")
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


def _fields(kind: str, raw: object, where: str, *, signal: bool = False) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise _bad(kind, where, "нужна таблица «имя = вид»")
    out: dict[str, str] = {}
    for name, typ in raw.items():
        if _FIELD.fullmatch(str(name)) is None or name == VARIANT_HOLE:
            raise _bad(kind, where, f"имя поля {name!r} не по форме")
        if not isinstance(typ, str) or not known_type(typ):
            raise _bad(kind, f"{where}.{name}", f"вида {typ!r} нет в перечне")
        element = item_of(typ) or base_of(typ)
        if element in SIGNAL_ONLY and not signal:
            raise _bad(kind, f"{where}.{name}", f"вид {element} — только у сигналов")
        # поле-причина — только кодом (перечнем кодов — тоже кодом); текст системы — рядом, видом os_text
        if _REASON_FIELD.fullmatch(str(name)) is not None and element != "reason_code":
            raise _bad(kind, f"{where}.{name}", "поле-причина — только reason_code")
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


def _owner(kind: str, raw: Mapping[str, Any]) -> str:
    owner = raw.get("owner")
    if owner is None:
        raise _bad(kind, "owner", "у записи нет владельца")
    if not isinstance(owner, str) or _OWNER.fullmatch(owner) is None:
        raise _bad(kind, "owner", f"владелец {owner!r} — «agent.<модуль>»")
    return owner


def _named(kind: str, raw: Mapping[str, Any], name: str, owner: str) -> str:
    """Имя «<модуль>.<имя>» из перечня модуля-владельца (`after_ack`, `after_fail`, `once`)."""
    value = str(_typed(kind, raw, name, str, "", ""))
    if not value:
        return ""
    if _NAMED.fullmatch(value) is None:
        raise _bad(kind, name, f"имя {value!r} не по форме «<модуль>.<имя>»")
    if value.rpartition(".")[0] != module_of(owner):
        raise _bad(kind, name, f"имя {value!r} — не модуля-владельца {owner}")
    return value


def _record(kind: str, raw: Mapping[str, Any]) -> Record:
    if _KIND.fullmatch(kind) is None or len(kind) > KIND_MAX:
        raise EventsError(f"{kind}: имя не по форме или длиннее {KIND_MAX} знаков")
    area = kind.split("_")[1]
    if area not in AREAS:
        raise EventsError(f"{kind}: области {area!r} нет в перечне")
    unknown = set(raw) - RECORD_FIELDS
    if unknown:
        raise _bad(kind, sorted(unknown)[0], "неизвестное поле записи")
    owner = _owner(kind, raw)

    side = raw.get("side", "")
    if (area == SIDED_AREA) != bool(side) or (side and side not in SIDES):
        raise _bad(kind, "side", "сторона нужна области gateway и только ей: server | gateway")

    variants = _strings(kind, raw.get("variants", []), "variants")
    for variant in variants:
        if _VARIANT.fullmatch(variant) is None or len(variant) > VARIANT_MAX:
            raise _bad(kind, "variants", f"вариант {variant!r} не по форме или длиннее {VARIANT_MAX} знаков")

    fields = _fields(kind, raw.get("fields", {}), "fields")
    if "audience" not in raw:
        raise _bad(kind, "audience", "у события нет адресатов")
    audience = _audience(kind, raw["audience"], "audience")
    urgency = _urgency(kind, raw.get("urgency", "normal"), "urgency")
    clears = _typed(kind, raw, "clears", bool, False, "")
    mail_now = _typed(kind, raw, "mail_now", bool, False, "")
    mail_always = _typed(kind, raw, "mail_always", bool, False, "")
    live_end = _typed(kind, raw, "live_end", bool, False, "")
    once = _named(kind, raw, "once", owner)
    after_ack = _named(kind, raw, "after_ack", owner)
    after_fail = _named(kind, raw, "after_fail", owner)
    digest = _typed(kind, raw, "digest", str, "", "") or area
    if _DIGEST.fullmatch(digest) is None:
        raise _bad(kind, "digest", f"группа сводки {digest!r} не по форме")

    thread_text = _typed(kind, raw, "thread", str, "", "")
    dedup_text = _typed(kind, raw, "dedup", str, "", "")
    live_text = _typed(kind, raw, "live", str, "", "")
    if clears and not thread_text:
        raise _bad(kind, "clears", "отбой без нити")
    if live_end and not live_text:
        raise _bad(kind, "live_end", "закрытие обновляемого сообщения без live")
    if "ttl" not in raw:
        raise _bad(kind, "ttl", "у события нет срока жизни")
    base = Resolved(
        kind=kind, variant="", area=area, owner=owner, side=str(side), audience=audience, urgency=urgency,
        ttl=_ttl(kind, _typed(kind, raw, "ttl", str, "", ""), fields, "ttl"),
        thread=_template(kind, thread_text, fields, "thread", may_miss=True, shared=True), clears=clears,
        dedup=_template(kind, dedup_text, fields, "dedup"), once=once,
        escalate=_escalate(kind, raw.get("escalate", ""), "escalate"), mail_now=mail_now, mail_always=mail_always,
        live=_template(kind, live_text, fields, "live", may_miss=True, shared=True), live_end=live_end,
        actions=_actions(kind, raw.get("actions", []), "actions"), after_ack=after_ack,
        after_fail=after_fail, digest=digest, fields=fields)

    overrides = raw.get("variant", {})
    if not isinstance(overrides, Mapping):
        raise _bad(kind, "variant", "нужна таблица уточнений по вариантам")
    resolved: dict[str, Resolved] = {"": base}
    for variant in variants:
        resolved[variant] = _variant(kind, raw, base, variant, overrides.get(variant, {}), live_text)
    stray = set(overrides) - set(variants)
    if stray:
        raise _bad(kind, f"variant.{sorted(stray)[0]}", "уточнение варианта, которого нет в перечне")
    for variant, one in resolved.items():
        at = f"variant.{variant}." if variant else ""
        if one.mail_always and set(one.audience) != {ADMIN}:
            raise _bad(kind, f"{at}mail_always", "письмо «всегда» уходит только администратору — адресаты не только admin")
        if (one.after_ack or one.after_fail) and one.ttl.kind != "none":
            raise _bad(kind, f"{at}ttl", "у записи с действием владельца срок только none: обязательство доставить "
                                         "не истекает")
        if one.clears and one.thread is None:
            # вариант вправе сменить нить, но не снять её: «снять пустую нить» сняло бы все события без нити
            raise _bad(kind, f"{at}thread", "отбой без нити")
        if one.urgency == "critical" and one.thread is not None and not one.clears and one.dedup is None \
                and not one.once:
            raise _bad(kind, f"{at}urgency", "срочное событие с нитью — с dedup или once: иначе повтор копится")

    sample = raw.get("sample", {})
    if not isinstance(sample, Mapping):
        raise _bad(kind, "sample", "нужна таблица «поле = значение»")
    every = {name for one in resolved.values() for name in one.fields}
    for name in sample:
        if name not in every:
            raise _bad(kind, f"sample.{name}", "такого поля в схеме нет")
    return Record(kind=kind, owner=owner, variants=variants, _resolved=resolved, _sample=dict(sample))


def _variant(kind: str, raw: Mapping[str, Any], base: Resolved, variant: str, over: object,
             live_text: str) -> Resolved:
    where = f"variant.{variant}"
    if not isinstance(over, Mapping):
        raise _bad(kind, where, "нужна таблица")
    extra = set(over) - VARIANT_FIELDS
    if extra:
        raise _bad(kind, f"{where}.{sorted(extra)[0]}", "это поле у варианта не уточняется")
    own = dict(base.fields)
    for name, typ in _fields(kind, over.get("fields", {}), f"{where}.fields").items():
        if name in own and own[name] != typ:
            raise _bad(kind, f"{where}.fields.{name}", "поле уже есть в общей схеме с другим видом")
        own[name] = typ
    urgency = _urgency(kind, over["urgency"], f"{where}.urgency") if "urgency" in over else base.urgency
    if "ttl" in over:
        ttl = _ttl(kind, _typed(kind, over, "ttl", str, "", f"{where}."), own, f"{where}.ttl")
    else:
        ttl = base.ttl
    live_end = _typed(kind, over, "live_end", bool, base.live_end, f"{where}.")
    if live_end and not live_text:
        raise _bad(kind, f"{where}.live_end", "закрытие обновляемого сообщения без live")
    return Resolved(
        kind=kind, variant=variant, area=base.area, owner=base.owner, side=base.side,
        audience=_audience(kind, over["audience"], f"{where}.audience") if "audience" in over else base.audience,
        urgency=urgency, ttl=ttl,
        thread=_template(kind, _typed(kind, over, "thread", str, base.thread.text if base.thread else "", f"{where}."),
                         own, f"{where}.thread" if "thread" in over else "thread", may_miss=True, shared=True),
        clears=base.clears, dedup=_template(kind, base.dedup.text if base.dedup else "", own, "dedup"),
        once=base.once,
        escalate=_escalate(kind, over["escalate"], f"{where}.escalate") if "escalate" in over else base.escalate,
        mail_now=_typed(kind, over, "mail_now", bool, base.mail_now, f"{where}."),
        mail_always=_typed(kind, over, "mail_always", bool, base.mail_always, f"{where}."),
        live=_template(kind, live_text, own, "live", may_miss=True, shared=True), live_end=live_end,
        actions=_actions(kind, over["actions"], f"{where}.actions") if "actions" in over else base.actions,
        after_ack=base.after_ack, after_fail=base.after_fail, digest=base.digest, fields=own)


def _signal(name: str, raw: Mapping[str, Any]) -> Signal:
    if _SIGNAL.fullmatch(name) is None or len(name) > KIND_MAX:
        raise EventsError(f"{name}: имя сигнала не по форме или длиннее {KIND_MAX} знаков")
    extra = set(raw) - SIGNAL_FIELDS
    if extra:
        raise _bad(name, sorted(extra)[0], "у сигнала только owner и fields")
    return Signal(name, _owner(name, raw), _fields(name, raw.get("fields", {}), "fields", signal=True))


def sample_problems(events: Mapping[str, Record]) -> tuple[str, ...]:
    """Образцы записей, чьё значение не своего вида, — «имя.поле: вид». Образец служит сторожу
    шаблонов показа (подставляется в шаблон), а не выпуску: каталог с таким образцом загружается,
    отказывает сторож."""
    out: list[str] = []
    for kind, record in events.items():
        every = {name: typ for v in ("", *record.variants) for name, typ in record.resolved(v).fields.items()}
        for name, value in record.own_sample.items():
            if name in every and not fits(every[name], value):
                out.append(f"{kind}.{name}: {every[name]}")
    return tuple(out)


def parse_all(text: str) -> Catalog:
    """Каталог из текста файла: события и сигналы. Порядок записей — порядок файла."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise EventsError(f"каталог событий не разобран: {e}") from None
    events: dict[str, Record] = {}
    signals: dict[str, Signal] = {}
    for kind, body in raw.items():
        if not isinstance(body, Mapping):
            raise EventsError(f"{kind}: запись — не таблица")
        if kind.startswith("sig_"):
            signals[kind] = _signal(kind, body)
        else:
            events[kind] = _record(kind, body)
    return Catalog(events, signals)


def parse(text: str) -> dict[str, Record]:
    """События каталога из текста файла (сигналы проверяются, но не отдаются)."""
    return dict(parse_all(text).events)


@functools.lru_cache(maxsize=4)
def _load(path: str) -> Catalog:
    return parse_all(Path(path).read_text(encoding="utf-8"))


def load_all(path: Path | str = PATH) -> Catalog:
    """Каталог из файла целиком; читается один раз на процесс."""
    return _load(str(path))


def load(path: Path | str = PATH) -> Mapping[str, Record]:
    """События каталога из файла."""
    return _load(str(path)).events


def catalog() -> Mapping[str, Record]:
    """События каталога поставки."""
    return load(PATH)


def signals() -> Mapping[str, Signal]:
    """Сигналы каталога поставки."""
    return _load(str(PATH)).signals


def well_formed(kind: str, variant: str = "") -> bool:
    """Имя события и вариант по форме каталога (имя — не длиннее `KIND_MAX`, вариант — пустой либо не длиннее
    `VARIANT_MAX`): то, что пришло с другого хоста, сверяется с этим до записи, а есть ли такая запись — уже
    сверка выпуска."""
    if _KIND.fullmatch(kind) is None or len(kind) > KIND_MAX:
        return False
    return not variant or (_VARIANT.fullmatch(variant) is not None and len(variant) <= VARIANT_MAX)


def thread_key(kind: str, variant: str = "", fields: Mapping[str, object] | None = None) -> str:
    """Ключ нити события каталога поставки по его полям — тот же, что считает очередь при выпуске: владелец
    снимает нить (`Emitter.withdraw`) ключом записи, а не своей копией шаблона. Записи нет или у неё нет
    нити — `EventsError`: снять «пустую нить» значило бы снять все события без нити."""
    record = catalog().get(kind)
    thread = None if record is None else record.resolved(variant).thread
    if thread is None:
        raise EventsError(f"{kind}: записи с нитью нет в каталоге")
    return thread.key(fields or {}, variant)


__all__ = ["Catalog", "EventsError", "PATH", "Record", "Resolved", "Signal", "Template", "Ttl", "VARIANT_HOLE",
           "catalog", "check_fields", "field_problem", "load", "load_all", "module_of", "parse", "parse_all",
           "sample_problems", "signals", "thread_key", "well_formed"]
