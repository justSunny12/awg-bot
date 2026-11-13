"""ops.py — исполнение договора модуля settings.

Файлы настроек — порт `Conf` (сборка отдаёт `files.Files`: те же файлы и тот же
кэш, что у всех мест установки). Разбор добавки при исчерпании — у модуля
трафика (`Bonuses`): правило записи одно на установку. Модуля трафика в сборке
нет (шлюз) — добавку здесь не записать.

Аварии на e-mail без подключённого ящика не включаются: письму некуда уйти, а
человек думал бы, что подстрахован. Подключён ли ящик, знает модуль почты своей
сборки — порт `mailbox`; сборка его не назвала — проверки нет.

Реакции модулей на свой ключ (`reactions`: ключ → что сделать) зовутся после
записи этого ключа операцией модуля: прежде их делал экран, записавший
настройку, — сразу, не дожидаясь такта. Запись при этом уже сделана: отказ
реакции её не отменяет (строка журнала, досведёт такт модуля).
"""
from __future__ import annotations

import json
import logging
from typing import Callable, Final, Mapping, Protocol

from awgbot.agent.settings import _ranges
from awgbot.agent.settings.files import Unwritable
from awgbot.agent.settings.model import FORMAT, KEY, NO_MAILBOX, UNWRITABLE, Key, Kind, Text, Value
from awgbot.agent.traffic.model import Bonus, BonusText
from awgbot.proto.errors import ApiError


class Conf(Protocol):
    """Файлы настроек установки."""

    def read(self, key: str) -> tuple[bool, object]:
        """(есть ли ключ в файле, значение)."""

    def write(self, key: str, value: object) -> None:
        """Записать значение; файл не разбирается — `files.Unwritable`."""


# тумблер «аварии на e-mail»: включить его можно только при подключённом ящике
MAIL_FALLBACK: Final = "notifications.email_fallback"

log = logging.getLogger("awgbot.agent")


class Bonuses(Protocol):
    """Разбор записи добавки при исчерпании — модуль трафика (`traffic.bonus_parse`)."""

    def bonus_parse(self, text: BonusText) -> Bonus: ...


def value_of(key: str, found: bool, held: object) -> Value:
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
    return Value(key=Key(key), kind=kind, text=text)


def _stored(bonus: Bonus) -> object:
    """Добавка — в файл в прежней форме: число для «ГБ» и «выключено», слово для процентов."""
    if bonus.kind == "off":
        return 0
    if bonus.kind == "gb":
        return bonus.gb
    if bonus.kind == "pct":
        return f"{bonus.pct}%"
    return f"{bonus.pct}% {bonus.cap}"


def _invalid(bad: _ranges.Bad) -> ApiError:
    return ApiError("invalid", {"why": bad.why, **bad.data})


class Settings:
    """Настройки установки (см. шапку)."""

    def __init__(self, *, conf: Conf, bonus: Bonuses | None = None,
                 mailbox: Callable[[], bool] | None = None,
                 reactions: Mapping[str, Callable[[], None]] | None = None) -> None:
        """`mailbox` — подключён ли ящик почты сейчас (модуль почты сборки); `reactions` —
        реакции модулей сборки на запись своего ключа (см. шапку)."""
        self._conf: Final = conf
        self._bonus: Final = bonus
        self._mailbox: Final = mailbox
        self._reactions: Final = dict(reactions or {})

    def get(self, keys: list[Key]) -> list[Value]:
        bad = [k for k in keys if not _ranges.key_ok(k)]
        if bad:
            raise ApiError("invalid", {"why": KEY, "key": bad[0]})
        return [value_of(k, *self._conf.read(k)) for k in keys]

    def set(self, key: Key, value: Text) -> Value:
        if not _ranges.key_ok(key):
            raise ApiError("invalid", {"why": KEY, "key": key})
        rule = _ranges.RULES.get(key)
        stored: object
        try:
            if rule is None:
                stored = _ranges.unlisted(key, value, *self._conf.read(key))
            elif rule.kind == "bonus":
                stored = self._bonus_of(key, value)
            else:
                stored = _ranges.parse(key, rule, value)
        except _ranges.Bad as e:
            raise _invalid(e) from None
        if key == MAIL_FALLBACK and stored is True and self._mailbox is not None and not self._mailbox():
            raise ApiError("failed", {"why": NO_MAILBOX})
        try:
            self._conf.write(key, stored)
        except Unwritable as e:
            raise ApiError("failed", {"why": UNWRITABLE, "detail": str(e)}) from None
        self._react(key)
        return value_of(key, *self._conf.read(key))

    def _react(self, key: str) -> None:
        react = self._reactions.get(key)
        if react is None:
            return
        try:
            react()
        except Exception as e:                           # noqa: BLE001 — записанное не откатывается
            log.warning("реакция на запись %s: %s", key, e)

    def _bonus_of(self, key: str, text: str) -> object:
        if self._bonus is None:
            raise _ranges.Bad(KEY, key=key)
        try:
            return _stored(self._bonus.bonus_parse(BonusText(text)))
        except ApiError:
            raise _ranges.Bad(FORMAT) from None
