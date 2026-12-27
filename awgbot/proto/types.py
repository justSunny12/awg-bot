"""types.py — словарь типов провода.

В сигнатурах `Api` и в моделях допустимы: `int`, `str`, `bool`, `None`;
`Literal[…]`, `StrEnum`; `tuple[T, ...]`, `list[T]`, `dict[str, T]`;
`T | None`; замороженный dataclass из допустимых, в том числе обобщённый
(`Page[T]`, `Ran[H]` — кодек подставляет аргумент типа в поля); псевдонимы ниже
(форма проверяется кодеком); пределы — `Annotated[T, Max(n)]`, `Annotated[T, Min(n)]`.
`float`, `datetime`, `bytes`, `Any`, `object` запрещены: деньги и байты —
целые, моменты — строкой, двоичное — дескриптором (`Fd`: по проводу идёт его
номер среди приложенных к сообщению, сам дескриптор — рядом, `SCM_RIGHTS`).

Инварианты значения. Замороженный dataclass вправе объявить метод
`wire_problem(self) -> str | None`: кодек зовёт его после
сборки значения на входе и перед отправкой на выходе. Непустой ответ — имя
нарушенного правила: на входе — отказ `invalid{why: shape, path}`, на выходе —
`internal` (договор нарушил исполнитель). Так держатся инварианты исхода
исполнения `Ran[H]` (`core/model.py`): `ok` — назван `how` и нет `why`,
`refused` — назван `why` и нет `how`, `timeout` — нет ни того, ни другого.

Секреты. Значение типа `WgPriv` и значение с пометой `Hidden()` не идут в журнал
действий, в данные отказа и в хранилище идемпотентности; ответ-секрет помечает
операция (`@read(secret=True)`, `@act(secret=True)` — `proto/ops.py`).

Форма по образцу, которую сверяет тело, а не кодек, — функцией рядом с псевдонимом
(`bot_token` у `BotToken`): отказ формы у такого значения предметный, его называет
договор операции, а не кодек; ту же функцию берут те, к кому значение приходит не
по проводу (служба хоста — дескриптором, проверка раздела документа шлюза).
"""
from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Callable, Final, Generic, NewType, TypeVar, get_args

Moment = NewType("Moment", str)      # ISO 8601 до секунд со смещением, одна форма: «2026-11-05T14:05:00+03:00»
Bytes = NewType("Bytes", int)        # число байт, ≥ 0
Seconds = NewType("Seconds", int)    # длительность в секундах, ≥ 0
Addr4 = NewType("Addr4", str)        # IPv4-адрес
Net4 = NewType("Net4", str)          # IPv4-сеть в записи CIDR, без битов хоста
IfAddr4 = NewType("IfAddr4", str)    # IPv4-адрес интерфейса с длиной префикса: «169.254.88.1/26» (биты хоста — можно)
Port = NewType("Port", int)          # 1…65535
WgKey = NewType("WgKey", str)        # открытый ключ WireGuard: base64 от 32 байт
WgPriv = NewType("WgPriv", str)      # закрытый или общий (PSK) ключ WireGuard: форма та же, значение — секрет
IfName = NewType("IfName", str)      # имя сетевого интерфейса
Actor = NewType("Actor", str)        # кто действует: «<поставщик>:<субъект>» — telegram:<id>, cli:root,
                                     # adapter:<имя>, system:<модуль>
Fd = NewType("Fd", int)              # открытый файловый дескриптор: только аргументом метода или ответом целиком
Fingerprint = NewType("Fingerprint", str)   # отпечаток файла: 12 знаков hex в нижнем регистре (из него строится
                                           # имя файла у получателя — иная форма в путь не попадает)
UiPrint = NewType("UiPrint", str)          # отпечаток части интерфейса, ждущей бота: первые 32 знака hex sha256
                                           # содержимого, нижний регистр (имя файла в каталоге агента — то же правило)

_FINGERPRINT = re.compile(r"[0-9a-f]{12}")
_UI_PRINT = re.compile(r"[0-9a-f]{32}")
_IFNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,14}")       # с буквы или цифры: имя уходит аргументом команды
_ACTOR = re.compile(r"telegram:[1-9][0-9]{0,18}|cli:root|adapter:[a-z][a-z0-9_]{0,31}"
                    r"|system:[a-z][a-z0-9_.]{0,63}")


def _moment(v: object) -> bool:
    if not isinstance(v, str) or len(v) > 40:
        return False
    try:
        moment = datetime.fromisoformat(v)
    except ValueError:
        return False
    # одна форма на момент: до секунд, со смещением «+ЧЧ:ММ» — моменты можно сравнивать и строкой у одного смещения
    return moment.tzinfo is not None and moment.isoformat(timespec="seconds") == v


def _addr4(v: object) -> bool:
    if not isinstance(v, str):
        return False
    try:
        return str(ipaddress.IPv4Address(v)) == v
    except ValueError:
        return False


def _net4(v: object) -> bool:
    if not isinstance(v, str) or "/" not in v:
        return False
    try:
        return str(ipaddress.IPv4Network(v, strict=True)) == v
    except ValueError:
        return False


def _ifaddr4(v: object) -> bool:
    if not isinstance(v, str) or "/" not in v:
        return False
    try:
        return str(ipaddress.IPv4Interface(v)) == v
    except ValueError:
        return False


def _wgkey(v: object) -> bool:
    if not isinstance(v, str) or len(v) != 44:
        return False
    try:
        return len(base64.b64decode(v, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


INT_MIN: Final = -(2 ** 63)             # целое провода — в пределах 64 бит: дальше оно ляжет в SQLite
INT_MAX: Final = 2 ** 63 - 1
STR_MAX: Final = 1 << 16                # байт UTF-8 в строке без своего предела: что больше — дескриптором
                                        # или с пределом, названным в договоре (`Annotated[str, Max(n)]`)


def _actor(v: str) -> bool:
    if _ACTOR.fullmatch(v) is None:
        return False
    return not v.startswith("telegram:") or int(v[9:]) <= INT_MAX


def _int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# форма псевдонима: что обязано выполняться и на входе, и на выходе
SHAPES: Final[dict[object, Callable[[object], bool]]] = {
    Moment: _moment,
    Bytes: lambda v: _int(v) and v >= 0,                                  # type: ignore[operator]
    Seconds: lambda v: _int(v) and v >= 0,                                # type: ignore[operator]
    Addr4: _addr4,
    Net4: _net4,
    IfAddr4: _ifaddr4,
    Port: lambda v: _int(v) and 1 <= v <= 65535,                          # type: ignore[operator]
    WgKey: _wgkey,
    WgPriv: _wgkey,
    IfName: lambda v: isinstance(v, str) and _IFNAME.fullmatch(v) is not None,
    Actor: lambda v: isinstance(v, str) and _actor(v),
    Fingerprint: lambda v: isinstance(v, str) and _FINGERPRINT.fullmatch(v) is not None,
    UiPrint: lambda v: isinstance(v, str) and _UI_PRINT.fullmatch(v) is not None,
}

# псевдонимы, чьё значение — секрет (см. шапку)
SECRETS: Final[frozenset[object]] = frozenset({WgPriv})


@dataclass(frozen=True)
class Max:
    """Предел сверху: длина строки и набора, значение числа."""
    n: int


@dataclass(frozen=True)
class Min:
    """Предел снизу: длина строки и набора, значение числа."""
    n: int


def most(tp: object) -> int:
    """Предел сверху из `Annotated`: тот, кто проверяет ввод до отправки, берёт его у договора, а не держит свою копию.
    Предела нет — `StopIteration`: спросили не тот тип."""
    return next(m.n for m in get_args(tp)[1:] if isinstance(m, Max))


def least(tp: object) -> int:
    """Предел снизу из `Annotated` — так же."""
    return next(m.n for m in get_args(tp)[1:] if isinstance(m, Min))


@dataclass(frozen=True)
class Hidden:
    """Помета секрета в `Annotated`: значение не идёт в журнал действий, данные отказа и
    хранилище идемпотентности (токен бота, пароль ящика на входе)."""


# ── текст ошибки системы ─────────────────────────────────────────────────────
# Слово errno, хвост вывода программы, ответ внешнего сервера — как есть. Отдельный тип поля
# отказа и события: вызывающий вправе только показать его (отдельной обрезанной строкой) или
# положить в журнал; решений по нему не принимают, в ключах нити и «один раз» он не участвует.
SYS_TEXT_MAX: Final = 1000              # в ответе и отказе операции
OS_TEXT_MAX: Final = 500                # в поле события (вид `os_text` каталога)
SysText = Annotated[str, Max(SYS_TEXT_MAX)]

_BREAKS: Final = re.compile(r"[\r\n\t\x00-\x1f\x7f]+")

# ── общие формы договоров агента ─────────────────────────────────────────────
# Одно понятие — один тип: договоры обеих ролей берут их отсюда, а не держат свои копии с разными пределами.
VERSION_MAX: Final = 24
Version = Annotated[str, Max(VERSION_MAX)]   # выпуск, как его показывают («5.0.0», «5.0.0.1»); пусто — неизвестен. Значение
                                             # приходит и со шлюза (обрезается до предела), поэтому формой не сверяется
Count = Annotated[int, Min(0)]          # счётчик: сколько чего-то есть или сделано
KEY_PRINT_MAX: Final = 9
KeyPrint = Annotated[str, Max(KEY_PRINT_MAX)]   # отпечаток пары ключей для сверки глазами: «ab12 cd34»
                                                # (`wire.gwchan.prints.key_fp`); пусто — нет

# Токен бота: номер бота (5–20 цифр ASCII; Telegram выдаёт номер до 19 цифр), двоеточие, тело. Пределы длины держит
# кодек, форму — `bot_token` у тех, кто токен принимает: агент (после `strip` — токен вставляют из буфера с переводом
# строки), команда установки, служба хоста (в строку файла окружения не попадёт ни перевод строки, ни кавычка, ни
# пробел). Секрет на входе — пометой `Hidden()`, а не в `SECRETS`: опечатка
# человека — предметный отказ операции, а не отказ кодека.
BotToken = Annotated[str, Min(20), Max(128), Hidden()]
_BOT_TOKEN = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,}")


def bot_token(text: str) -> bool:
    """Строка — токен бота по форме, целиком (без пробельных по краям)."""
    return isinstance(text, str) and _BOT_TOKEN.fullmatch(text) is not None


def one_line(text: str) -> str:
    """Имя, набранное человеком, — одной строкой: переводы строк и повторные пробелы — пробел (одни пробелы — как есть)."""
    return " ".join(str(text).split()) or str(text)


def sys_text(raw: object, limit: int = SYS_TEXT_MAX) -> str:
    """Привести текст системы к виду поля: одна строка (переводы строк и управляющие знаки —
    пробелом), без пробелов по краям, не длиннее `limit` знаков (обрезанное кончается «…»).
    Единственное место обрезки: его зовёт тот, кто кладёт текст в отказ (`limit` по умолчанию)
    или в событие (`OS_TEXT_MAX`)."""
    text = _BREAKS.sub(" ", str(raw)).strip()
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


@dataclass(frozen=True)
class Applied:
    """Ответ команды, несущей полный образ ресурса: изменился ли хост и какое
    поколение образа теперь принято."""
    changed: bool
    gen: int


T = TypeVar("T")


@dataclass(frozen=True)
class Page(Generic[T]):
    """Страница списка: элементы и курсор следующей (нет — список кончился). Курсор
    непрозрачен: его смысл знает владелец списка, клиент только передаёт его обратно
    аргументом следующего вызова."""
    items: tuple[T, ...]
    next: int | None = None
