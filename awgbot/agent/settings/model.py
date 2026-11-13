"""model.py — типы договора модуля settings: настройки установки."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max

Key = Annotated[str, Max(128)]               # «<файл>.<путь в нём>»: app.network.server_host
Text = Annotated[str, Max(512)]              # значение для записи — словом

# Вид значения в файле. `absent` — ключа в файле нет (умолчание ставит место показа); `null` — ключ
# есть, значение пустое; `json` — список или раздел целиком (слово — JSON).
Kind = Literal["absent", "null", "bool", "int", "float", "str", "json"]


@dataclass(frozen=True)
class Value:
    """Значение ключа: вид и слово. `bool` — «true»/«false», числа — десятичной записью,
    `str` — как есть, `json` — JSON, `absent` и `null` — пустое слово."""
    key: Key
    kind: Kind
    text: Annotated[str, Max(16_384)]


# причины отказов `invalid{why}` — значение или ключ не прошли таблицу допустимого
KEY: Final = "key"                       # ключ не «<файл>.<путь>» или записывать его нельзя (`key`)
FORMAT: Final = "format"                 # слово не разбирается как значение вида ключа
RANGE: Final = "range"                   # число вне пределов (`lo`, `hi`)
CHOICE: Final = "choice"                 # значение не из допустимых (`choices`)
NOT_TOGGLE: Final = "not_toggle"         # ключа нет в таблице, и в файле под ним не тумблер
EMPTY: Final = "empty"                   # пусто, а значение обязательно
IP_TYPO: Final = "ip_typo"               # цифры и точки, но не IP-адрес — опечатка в октетах
HOST: Final = "host"                     # не IP-адрес и не доменное имя
LONG: Final = "long"                     # длиннее допустимого (`max`)
ADDRESS: Final = "address"               # не IP-адрес (у адреса резолвера) или не адрес почты

# причины отказа `failed{why}`
UNWRITABLE: Final = "unwritable"         # файл настроек не разбирается на запись (`detail` — слова хранилища)
NO_MAILBOX: Final = "no_mailbox"         # аварии на e-mail включают без подключённого ящика
