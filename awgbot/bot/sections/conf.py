"""conf.py — настройки установки глазами бота: операциями модуля настроек агента.

Чтение — одной операцией на все ключи, которые нужны обработчику (`read`):
ответ — снимок `Conf` с прежними `get` / `get_int` / `get_bool` (умолчание
ставит место показа, как прежде). Запись — `write`: значение проверяет агент
по своей таблице допустимого; отказ — `Invalid` (причина агента), файл
настроек не разбирается на запись — `Unwritable` со словами хранилища.

Модуль настроек зовётся в процессе — у агента, которого собрал прежний слой
(`services.agent`): кто вправе нажать кнопку раздела, пока решает доступ бота
(администратор — по его правилам), как и для остальных действий из чата.
"""
from __future__ import annotations

import json
from typing import Any, Final, Iterable, Mapping

from awgbot.agent.settings.model import UNWRITABLE, Value
from awgbot.bot.handlers.common import call
from awgbot.proto.errors import CODES, ApiError

ABSENT: Final = object()                     # ключа в файле нет — у места показа своё умолчание
_TRUE: Final = ("1", "true", "yes", "on")
_INVALID: Final = CODES["invalid"]
_FAILED: Final = CODES["failed"]


class Refused(Exception):
    """Запись не прошла. Своих слов у отказа нет: всплывашка из него — общая
    «внутренняя ошибка», как у прежнего отказа файла настроек; текст — слова
    хранилища (у отказа файла) или пусто."""

    def __init__(self, why: str, detail: str = "", data: Mapping[str, object] | None = None) -> None:
        super().__init__(detail)
        self.why: Final = why
        self.data: Final[dict[str, object]] = dict(data or {})


class Invalid(Refused):
    """Значение не прошло таблицу допустимого агента (`why` — причина агента)."""


class Unwritable(Refused):
    """Файл настроек не разбирается на запись (правили руками); текст — слова хранилища."""


def decode(value: Value) -> Any:
    """Значение файла из слова агента: тот же тип, что отдал бы файл."""
    kind, text = value.kind, value.text
    if kind == "absent":
        return ABSENT
    if kind == "null":
        return None
    if kind == "bool":
        return text == "true"
    if kind == "int":
        return int(text)
    if kind == "float":
        return float(text)
    if kind == "json":
        return json.loads(text)
    return text


def encode(value: object) -> str:
    """Значение для записи — словом агента: тумблер — «true»/«false», число — десятичной записью."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class Conf:
    """Снимок прочитанных ключей с прежним поведением чтения файла настроек."""

    def __init__(self, values: Mapping[str, Any]) -> None:
        self._values: Final = dict(values)

    def get(self, key: str, default: Any = None) -> Any:
        got = self._values.get(key, ABSENT)
        return default if got is ABSENT else got

    def get_int(self, key: str, default: int = 0) -> int:
        v = self.get(key, default)
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        v = self.get(key, default)
        return bool(v) if isinstance(v, bool) else str(v).strip().lower() in _TRUE


async def read(services: Any, keys: Iterable[str]) -> Conf:
    """Ключи одной операцией агента (`settings.get`)."""
    got = await call(services.agent.settings.get, list(dict.fromkeys(keys)))
    return Conf({v.key: decode(v) for v in got})


async def write(services: Any, key: str, value: object) -> None:
    """Записать значение операцией агента (`settings.set`). Отказ таблицы — `Invalid`,
    отказ файла — `Unwritable`; прочие отказы агента — как есть."""
    try:
        await call(services.agent.settings.set, key, encode(value))
    except ApiError as e:
        why = str(e.data.get("why") or "")
        if e.code == _FAILED and why == UNWRITABLE:
            raise Unwritable(why, str(e.data.get("detail") or ""), e.data) from None
        if e.code == _INVALID:
            raise Invalid(why, "", e.data) from None
        raise


__all__ = ["ABSENT", "Conf", "Invalid", "Refused", "Unwritable", "decode", "encode", "read", "write"]
