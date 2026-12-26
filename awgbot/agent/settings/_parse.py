"""_parse.py — разбор значения по объявлению: слово записи и значение из файла.

Пределы и ряды — те же, что у ввода в чате (их называет объявление владельца, `Limits`), формы
слова — закрытый перечень `Form`. Число, которое человек вводит в одних единицах, а файл хранит в
других, здесь — в единицах файла.

Ключ объявлен без `settable` — пишется только тумблер, только у ключа вида bool и только поверх
тумблера или пустого места:
так кнопка-тумблер прежних выпусков, которой уже нет на экранах, по-прежнему переворачивает своё
значение, но не перепишет строку, число или целый раздел файла.

Значение из файла (правка руками) принимается тем же правилом, что слово записи, но с прежней
терпимостью к виду: тумблер, вписанный словом («yes», «on», «1»), — тумблер; число словом или целым
числом с точкой — число. Пустое значение (`null`) — как ключа нет: работает умолчание.
"""
from __future__ import annotations

import ipaddress
import json
import re
from typing import Final, Literal, TypeVar

from awgbot.agent.settings.model import (ADDRESS, CHOICE, EMPTY, FORMAT, HOST, IP_TYPO, KEY, LONG, NOT_TOGGLE, RANGE,
                                         FlawWhy, Key, Kind, Limits, Setting, Value)

_KEY: Final = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+")
_BOOL: Final = {"true": True, "false": False}
# так тумблер пишут в файле руками: поверх этого (и поверх пустого места) тумблер пишется; из файла — читается
_TRUE_WORDS: Final = frozenset({"1", "true", "yes", "on"})
_FALSE_WORDS: Final = frozenset({"0", "false", "no", "off", ""})
_HOSTNAME: Final = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+")
MAIL_MAX: Final = 254
VALUE_MAX: Final = 64               # что записано в файле — в строке события, обрезано


BadWhy = Literal["key", "format", "range", "choice", "not_toggle", "empty", "ip_typo", "host", "long", "address"]


class Bad(Exception):
    """Значение не прошло объявление: причина словом договора и её данные — у `range` пределы `lo`/`hi`,
    у `choice` допустимые `choices`, у `long` предел `max`, у `key`/`not_toggle` сам ключ."""

    def __init__(self, why: BadWhy, *, lo: int | None = None, hi: int | None = None,
                 choices: list[str] | None = None, max: int | None = None, key: str = "") -> None:
        super().__init__(why)
        self.why: Final[BadWhy] = why
        self.lo, self.hi, self.choices, self.max, self.key = lo, hi, choices, max, key


def key_ok(key: str) -> bool:
    """Ключ вида «<основа>.<путь>»."""
    return bool(_KEY.fullmatch(key))


# ── формы слова ──────────────────────────────────────────────────────────────

def _host(text: str) -> None:
    """IPv4 или доменное имя. «10.8.1.300» — опечатка в адресе, а не имя: цифры и точки проходят
    проверку имени, и ссылка ушла бы в никуда. IPv6 — отказ: продукт выдаёт и слушает только IPv4.
    Тот же приговор у проверки адреса сервера модулем конфигураций — их сверяет общая таблица тестов."""
    if not text:
        raise Bad(EMPTY)
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.version == 4:
            return
        raise Bad(HOST)
    if re.fullmatch(r"[0-9.]+", text):
        raise Bad(IP_TYPO)
    if not _HOSTNAME.fullmatch(text):
        raise Bad(HOST)


def _ip(text: str) -> None:
    """Один IP-адрес без зоны IPv6: в зоне любые знаки, а значение идёт в конфиги."""
    try:
        if "%" in text:
            raise ValueError(text)
        ipaddress.ip_address(text)
    except ValueError:
        raise Bad(ADDRESS) from None


def _net4(text: str) -> None:
    try:
        net = ipaddress.ip_network(text, strict=True)
    except ValueError:
        raise Bad(ADDRESS) from None
    if net.version != 4:
        raise Bad(ADDRESS)


def _mail(text: str) -> None:
    """Адрес почты; пусто — можно (код идёт на сам ящик)."""
    t = text.strip()
    if not t:
        return
    if not ("@" in t and "." in t.rsplit("@", 1)[-1] and " " not in t and len(t) <= MAIL_MAX):
        raise Bad(ADDRESS)


def _form(form: str, text: str) -> None:
    if form == "host":
        _host(text)
    elif form == "ip":
        if not text:
            raise Bad(EMPTY)
        _ip(text)
    elif form == "ip_or_empty":
        if text:                     # второй адрес резолвера: пусто — его нет
            _ip(text)
    elif form == "net4":
        _net4(text)
    elif form == "mail_or_empty":
        _mail(text)
    elif form == "name":
        if not text:
            raise Bad(EMPTY)


# ── слово записи ─────────────────────────────────────────────────────────────

def parse_bool(text: str) -> bool:
    if text not in _BOOL:
        raise Bad(FORMAT)
    return _BOOL[text]


def _int(limits: Limits, number: int) -> int:
    if limits.lo is not None and number < limits.lo or limits.hi is not None and number > limits.hi:
        raise Bad(RANGE, lo=limits.lo, hi=limits.hi)
    if limits.choices and number not in limits.choices:
        raise Bad(CHOICE, choices=[str(c) for c in limits.choices])
    return number


def _str(limits: Limits, text: str) -> str:
    if limits.choices and text not in limits.choices:
        raise Bad(CHOICE, choices=[str(c) for c in limits.choices])
    if limits.max is not None and len(text) > limits.max:
        raise Bad(LONG, max=limits.max)
    _form(limits.form, text)
    return text


V = TypeVar("V")


def _custom(limits: Limits, held: V) -> V:
    """Вид `custom`: разбирает проверка владельца, но ряд объявления сверяется и у него (регистр и пробелы по краям —
    дело владельца)."""
    if limits.choices and str(held).strip().lower() not in {str(c).lower() for c in limits.choices}:
        raise Bad(CHOICE, choices=[str(c) for c in limits.choices])
    return held


def parse(decl: Setting[object], text: str) -> object:
    """Слово записи → значение файла по объявлению; не прошло — `Bad`. Вид `custom` — слово как
    есть, только в ряду объявления: его разбирает проверка владельца."""
    kind = decl.limits.kind
    if kind == "bool":
        return parse_bool(text)
    if kind == "int":
        try:
            number = int(text)
        except ValueError:
            raise Bad(FORMAT) from None
        return _int(decl.limits, number)
    if kind == "str":
        return _str(decl.limits, text)
    if kind in ("list", "map"):
        try:
            got = json.loads(text)
        except ValueError:
            raise Bad(FORMAT) from None
        if not isinstance(got, list if kind == "list" else dict):
            raise Bad(FORMAT)
        return got
    return _custom(decl.limits, text)


def shaped(decl: Setting[object], text: str) -> None:
    """Слово записи разбирается видом объявления (без пределов, ряда и формы): тумблер, число,
    перечень, раздел; слово и `custom` — любое. Не разбирается — `Bad(FORMAT)`."""
    kind = decl.limits.kind
    if kind == "bool":
        parse_bool(text)
    elif kind == "int":
        try:
            int(text)
        except ValueError:
            raise Bad(FORMAT) from None
    elif kind in ("list", "map"):
        try:
            got = json.loads(text)
        except ValueError:
            raise Bad(FORMAT) from None
        if not isinstance(got, list if kind == "list" else dict):
            raise Bad(FORMAT)


def toggle_over(found: bool, held: object) -> bool:
    """Поверх `held` можно записать тумблер: ключа нет, значение пустое, тумблер или слово
    тумблера, вписанное руками."""
    if not found or held is None or isinstance(held, bool):
        return True
    return str(held).strip().lower() in _TRUE_WORDS | _FALSE_WORDS


def toggle(decl: Setting[object], text: str, found: bool, held: object) -> bool:
    """Ключ без `settable`: только тумблер, только у ключа, объявленного тумблером, и только поверх
    тумблера или пустого места. Число или слово под ключом другого вида тумблером не пишется и
    поверх пустого места: запись кладёт значение в память как есть, и владелец прочёл бы `true`
    числом 1."""
    value = parse_bool(text)
    if decl.limits.kind != "bool" or not toggle_over(found, held):
        raise Bad(NOT_TOGGLE, key=decl.key)
    return value


def invalid_key(key: str) -> Bad:
    return Bad(KEY, key=key)


# ── значение из файла ────────────────────────────────────────────────────────

_FLAW: Final[dict[str, FlawWhy]] = {FORMAT: "format", RANGE: "range", CHOICE: "choice", LONG: "long",
                                     EMPTY: "form", IP_TYPO: "form", HOST: "form", ADDRESS: "form"}


def flaw_of(bad: Bad) -> FlawWhy:
    """Причина отказа разбора — словом строки события."""
    return _FLAW.get(bad.why, "format")


def from_file(decl: Setting[object], held: object) -> object:
    """Значение файла → значение вида объявления; не прошло — `Bad`."""
    kind, limits = decl.limits.kind, decl.limits
    if kind == "bool":
        if isinstance(held, bool):
            return held
        word = str(held).strip().lower() if isinstance(held, (str, int)) else None
        if word in _TRUE_WORDS:
            return True
        if word in _FALSE_WORDS:
            return False
        raise Bad(FORMAT)
    if kind == "int":
        if isinstance(held, bool):
            raise Bad(FORMAT)
        if isinstance(held, int):
            return _int(limits, held)
        if isinstance(held, float) and held.is_integer():
            return _int(limits, int(held))
        if isinstance(held, str):
            try:
                return _int(limits, int(held.strip()))
            except ValueError:
                raise Bad(FORMAT) from None
        raise Bad(FORMAT)
    if kind == "str":
        if isinstance(held, (dict, list)):
            raise Bad(FORMAT)
        return _str(limits, held if isinstance(held, str) else str(held))
    if kind == "list":
        if not isinstance(held, list):
            raise Bad(FORMAT)
        return held
    if kind == "map":
        if not isinstance(held, dict):
            raise Bad(FORMAT)
        return held
    return _custom(limits, held)


def word_of(held: object) -> str:
    """Значение словом — для проверки владельца и строки события: тумблер — «true»/«false»,
    перечень и раздел — JSON."""
    if isinstance(held, bool):
        return "true" if held else "false"
    if isinstance(held, (list, tuple, dict)):
        return json.dumps(held, ensure_ascii=False, default=str)
    return "" if held is None else str(held)


def value_of(key: str, found: bool, held: object, *, refused: bool = False) -> Value:
    """Значение файла словом договора (`Value`)."""
    kind: Kind
    if not found:
        kind, text = "absent", ""
    elif held is None:
        kind, text = "null", ""
    elif isinstance(held, bool):
        kind, text = "bool", "true" if held else "false"
    elif isinstance(held, int):
        kind, text = "int", str(held)
    elif isinstance(held, float):
        kind, text = "float", repr(held)
    elif isinstance(held, str):
        kind, text = "str", held
    elif isinstance(held, (list, tuple, dict)):
        kind, text = "json", json.dumps(held, ensure_ascii=False, default=str)
    else:                                   # дата и прочее, что YAML разобрал сам, — словом
        kind, text = "str", str(held)
    return Value(key=Key(key), kind=kind, text=text, refused=refused)


__all__ = ["FORMAT", "Bad", "flaw_of", "from_file", "invalid_key", "key_ok", "parse", "parse_bool", "shaped", "toggle",
           "toggle_over", "value_of", "word_of"]
