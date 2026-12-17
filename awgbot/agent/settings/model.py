"""model.py — типы договора модуля settings: настройки установки и форма их объявления.

Настройку объявляет модуль-владелец в своём `model.py` — `SETTINGS: Final = (Setting(...), …)`;
константа объявления (`ONLINE_AFTER: Final = Setting(...)`) — единственное место, где написаны
ключ и умолчание. Владелец читает своё через `Base.conf` ядра, чужое значение берёт чтением
договора владельца по смыслу, не ключом. Экран настроек читает и пишет по ключу только
операциями `settings.get` / `rules` / `set`. Таблицу роли собирает `collect` из `SETTINGS`
модулей роли; ключ, объявленный дважды, — отказ сборки.

Договор `settings` импортируют договоры всех модулей выше него и бот. `identity` и `access`
(ниже) настроек не объявляют. Настройки ядра (планировщик, журнал действий, уборка историй)
объявляет этот модуль за ядро (`KERNEL_SETTINGS`): ядро договоров не импортирует.

Правка файлов руками остаётся. Что из файла действует, решает этот модуль: значение под
объявленным ключом принимается, если прошло вид и пределы объявления и проверку владельца ключа;
не прошло — ключ работает на прежнем принятом значении процесса (при старте прежнего нет — на
умолчании объявления), администратору — событие `evt_service_settings_refused` (файл, ключ, что не
так); незнакомый ключ в файле раскладки (под ним нет объявления) не действует и называется тем же
событием. Запуск из-за этого не срывается, файл не переписывается.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType
from typing import Annotated, Final, Generic, Literal, Sequence, TypeVar

from awgbot.proto.types import Max

T = TypeVar("T")

# ── объявление настройки ─────────────────────────────────────────────────────
# вид объявленного значения; `custom` — слово, которое разбирает владелец своей проверкой
DeclKind = Literal["bool", "int", "str", "list", "map", "custom"]
# форма слова (закрытый перечень): host — IP или доменное имя; ip — один IP-адрес; ip_or_empty — IP-адрес
# или пусто; net4 — IPv4-сеть CIDR; mail_or_empty — адрес почты или пусто; name —
# непустое имя
Form = Literal["", "host", "ip", "ip_or_empty", "net4", "mail_or_empty", "name"]
# единица значения — факт объявления (для приглашения к вводу); пересчёт ввода, если он нужен, — у клиента
Unit = Literal["", "s", "min", "h", "d", "pct", "gb", "c"]
Restore = Literal["copy", "line", "current"]  # правило значения после восстановления копии (`Setting.restore`)


@dataclass(frozen=True)
class Limits:
    """Что допустимо под ключом: вид
    значения в файле; пределы числа — в единицах файла; ряд значений; форма и предел длины
    слова; `unit` — единица значения (период замера: `unit="min"`).
    Позиционно: `Limits("int", 1, 65535)` — вид, нижний и верхний пределы."""
    kind: DeclKind
    lo: int | None = None
    hi: int | None = None
    choices: tuple[int | str, ...] = ()
    form: Form = ""
    max: int | None = None
    unit: Unit = ""


@dataclass(frozen=True)
class Setting(Generic[T]):
    """Объявленная настройка — окончательная форма `Setting(key, default, Limits(...), file)`.

    `key` — «<основа>.<путь>», как в файлах прежних выпусков (`app.routing.enabled`); `file` —
    файл каталога части (`agent/routing.yaml`), путь в нём — путь ключа без основы (исключения
    раскладки — строки `common/conflayout.ROWS`; сторож: у каждого объявленного ключа ровно одна
    строка раскладки и тот же файл). `hot` — значение читается при каждом обращении (иначе один
    раз на процесс: правка требует перезапуска). `settable` — значение пишется операцией
    `settings.set`; без него операция пишет только тумблер, только у ключа вида bool и только поверх
    тумблера или пустого места (ключи, которые на этом хосте задаёт сервер AWG, — `build(fed=…)` роли
    шлюза — операцией не пишутся вовсе). `secret` — значение
    лежит в файле секретов части и через настройки не читается и не пишется (`kernel.secretfile`).
    `restore` — откуда значение после восстановления копии: `copy` —
    из файла копии; `line` — на той же линии живое (роздано в конфиги устройств и линки), на другой — из
    копии; `current` — живое на любой линии (факт этого хоста). Живого ключа нет — нет и в итоге."""
    key: str
    default: T
    limits: Limits
    file: str
    hot: bool = True
    settable: bool = False
    secret: bool = False
    restore: Restore = "copy"


def collect(defs: Sequence[ModuleType]) -> tuple[Setting[object], ...]:
    """Таблица объявлений роли: `SETTINGS` модулей `defs` (модули `model` в порядке слоёв) и
    `KERNEL_SETTINGS`. Ключ дважды — `AssemblyError` сборки."""
    from awgbot.agent.kernel.wiring import AssemblyError       # договор ядро не грузит на импорте
    out: list[Setting[object]] = []
    seen: set[str] = set()
    given = [d for m in defs for d in getattr(m, "SETTINGS", ())]
    # модуль `settings` объявляет настройки ядра своими (`SETTINGS = KERNEL_SETTINGS`): то же объявление второй
    # раз — не повтор ключа; другое объявление под ключом ядра — повтор
    kernel = [k for k in KERNEL_SETTINGS if not any(k is d for d in given)]
    for decl in (*given, *kernel):
        if decl.key in seen:
            raise AssemblyError(f"настройка {decl.key} объявлена дважды")
        seen.add(decl.key)
        out.append(decl)
    return tuple(out)


# ── ответы операций ──────────────────────────────────────────────────────────
Key = Annotated[str, Max(128)]               # «<основа>.<путь>»: app.network.server_host
Text = Annotated[str, Max(512)]              # значение для записи — словом

# Вид значения в файле. `absent` — ключа в файле нет; `null` — ключ есть, значение пустое;
# `json` — список или раздел целиком (слово — JSON); `secret` — значение секретное: слово пусто.
Kind = Literal["absent", "null", "bool", "int", "float", "str", "json", "secret"]
RuleKind = Literal["bool", "int", "str", "list", "map", "custom", "none"]     # `DeclKind` и none — ключ не объявлен


@dataclass(frozen=True)
class Value:
    """Значение ключа: вид и слово — как лежит в файле (`bool` — «true»/«false», числа —
    десятичной записью, `json` — JSON, `absent`, `null`, `secret` — пустое слово). `refused` —
    записанное в файле не принято (правка руками вне правил ключа): действует прежнее принятое
    значение, при старте — умолчание."""
    key: Key
    kind: Kind
    text: Annotated[str, Max(16_384)]
    refused: bool = False


# Почему значение файла не принято (поле `why` вида `setting_flaw` события `evt_service_settings_refused`):
# unknown — ключ в файле раскладки, под которым нет объявления; format — не разбирается видом объявления;
# range — число вне пределов; choice — не из ряда; long — длиннее допустимого; form — не по форме слова
# (адрес, сеть, имя); owner — не прошло проверку владельца ключа (`Owners.checked`); file — файл не разобран
# целиком (тогда `key` пуст, действуют прежние значения всех его ключей)
FlawWhy = Literal["unknown", "format", "range", "choice", "long", "form", "owner", "file"]


@dataclass(frozen=True)
class RuleInfo:
    """Что допустимо под ключом — для приглашения к вводу и кнопок-циклов (имя `Rule` занято
    правилом операции `access.model.Rule`): вид, пределы в единицах
    файла, ряд, форма, предел длины, умолчание словом (то, что действует, когда ключа в файле
    нет), `unit` — единица значения. `kind` = `none` — ключ не объявлен:
    не действует и не пишется."""
    key: Key
    kind: RuleKind
    lo: int | None
    hi: int | None
    choices: Annotated[tuple[Annotated[str, Max(64)], ...], Max(32)]
    form: Form
    max: int | None
    default: Annotated[str, Max(16_384)]
    unit: Unit
    writable: bool                           # пишется операцией `set`
    restart: bool                            # правка действует после перезапуска службы (`hot=False`)


@dataclass(frozen=True)
class Held:
    """Ключ и его действующее значение JSON-словом (`settings.values`) либо значение к записи
    (`settings.fed_put`)."""
    key: Key
    value: Annotated[str, Max(16_384)]


@dataclass(frozen=True)
class FedPut:
    """Итог записи значений, присланных сервером AWG: что записано; `failed` — ключ, на котором запись
    отказала (пусто — всё записано): записанное до него возвращено к прежним значениям, и `written` тогда
    пусто — записанным не осталось ничего; `why` — почему: `value` — ключ не из присланных сервером или значение
    не принято объявлением и проверкой владельца, `write` — файл не записан."""
    written: Annotated[tuple[Key, ...], Max(256)]
    failed: Annotated[str, Max(128)] = ""
    why: Literal["", "value", "write"] = ""


TzName = Annotated[str, Max(64)]             # имя пояса IANA («Asia/Yekaterinburg») или «UTC+5»
ZoneSource = Literal["host", "conf", "conf_bad"]


@dataclass(frozen=True)
class Zone:
    """Пояс показа установки: `name` — действующий пояс; `source` — откуда: пояс хоста, ключ
    `timezone` настроек, либо ключ не разобран (`conf_bad`: действует пояс хоста, `bad` — что
    записано в файле); `host` — пояс хоста."""
    name: TzName
    source: ZoneSource
    host: TzName
    bad: Annotated[str, Max(64)] = ""


# ── причины отказов ──────────────────────────────────────────────────────────
# `invalid{why}`
KEY: Final = "key"                       # ключ не «<основа>.<путь>», не объявлен или секретный (`key`)
FORMAT: Final = "format"                 # слово не разбирается как значение вида ключа
RANGE: Final = "range"                   # число вне пределов (`lo`, `hi`)
CHOICE: Final = "choice"                 # значение не из допустимых (`choices`)
NOT_TOGGLE: Final = "not_toggle"         # ключ без `settable` не тумблер или в файле под ним не тумблер
EMPTY: Final = "empty"                   # пусто, а значение обязательно
IP_TYPO: Final = "ip_typo"               # цифры и точки, но не IP-адрес
HOST: Final = "host"                     # не IP-адрес и не доменное имя
LONG: Final = "long"                     # длиннее допустимого (`max`)
ADDRESS: Final = "address"               # не IP-адрес, не сеть или не адрес почты
FED: Final = "fed"                       # ключ на этом хосте задаёт сервер AWG (документ шлюзу) — операцией не пишется
# `failed{why}`
UNWRITABLE: Final = "unwritable"         # файл настроек не разбирается на запись (правили руками); прежние
                                         # значения целы; `file` — имя файла части, `line` — строка (0 — неизвестна)

# ── настройки ядра (объявляет settings за ядро) ──────────────────────────────
# Файл — по раскладке (`app.timezone`, `app.scheduler`, `app.misfire_grace`, `app.history` — `agent/schedule.yaml`).
# Пределы, кроме `monitor_minutes`, в таблице допустимого не названы — только вид; ключи без `settable` пишутся
# операцией только тумблером и только вида bool.
_SCH: Final = "agent/schedule.yaml"
MONITOR_MINUTES: Final = Setting("app.scheduler.monitor_minutes", 3, Limits("int", 1, 1440, unit="min"), _SCH,
                                 settable=True)
GRACE_INTERVAL_S: Final = Setting("app.misfire_grace.interval_seconds", 120, Limits("int", 0), _SCH, hot=False)
GRACE_EXPIRY_S: Final = Setting("app.misfire_grace.expiry_seconds", 300, Limits("int", 0), _SCH, hot=False)
GRACE_CRON_S: Final = Setting("app.misfire_grace.cron_seconds", 3600, Limits("int", 0), _SCH, hot=False)
RETENTION_YEARS: Final = Setting("app.history.retention_years", 2, Limits("int", 1), _SCH)
ACTION_LOG_DAYS: Final = Setting("app.history.action_log_days", 730, Limits("int", 1), _SCH)
TIMEZONE: Final = Setting("app.timezone", "", Limits("str", max=64), _SCH, hot=False)
KERNEL_SETTINGS: Final = (MONITOR_MINUTES, GRACE_INTERVAL_S, GRACE_EXPIRY_S, GRACE_CRON_S, RETENTION_YEARS,
                          ACTION_LOG_DAYS, TIMEZONE)
SETTINGS: Final = KERNEL_SETTINGS
