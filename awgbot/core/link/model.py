"""model.py — типы договора модуля link."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import IfName, Max, Net4, Port

CONF_LINES = 64                          # строк конфига интерфейса
ENV_LINES = 24                           # добавок к окружению скрипта
OUT_MAX = 4000                           # знаков вывода скрипта в ответе
# `how` итога, когда скрипт снят по сроку: строки-итога нет, и срок вызывающий узнаёт по этому слову,
# а не по словам вывода (своих итогов с таким словом у скриптов нет)
HOW_TIMEOUT: Final = "timeout"
ConfKind = Literal["link", "uplink", "rsvlink"]   # вид конфига по белому списку gw-wg-allow.list
RsvMode = Literal["status", "reassert", "open", "close", "down", "remove", "tg"]   # режимы скрипта линка к резерву
RSV_ARG = 1024
# режимы скрипта линка слота, которые зовёт агент (полная постановка и режимы юнита — не здесь)
SlotMode = Literal["reassert", "adopt", "join-stage", "join-revert", "join-drop", "rekey", "rollback",
                   "rekey-stage", "rekey-commit", "rekey-revert", "rekey-drop"]
PairMode = Literal["stage", "join", "set-peer", "set-endpoint", "rekey-stage", "rekey-commit", "rekey-drop",
                   "rollback"]   # линк пары
SLOT_ENV_VALUE = 8192                    # значение окружения скрипта линка слота: строка I1 длиннее обычной


@dataclass(frozen=True)
class ConfLine:
    """Строка конфига интерфейса: секция (`Interface`/`Peer`, порядковый номер
    секции — чтобы различать нескольких пиров), ключ, значение."""
    section: Annotated[str, Max(16)]
    index: Annotated[int, Max(16)]
    key: Annotated[str, Max(32)]
    value: Annotated[str, Max(1024)]


@dataclass(frozen=True)
class Conf:
    """Конфиг интерфейса параметрами: вид, строки, штамп контракта."""
    kind: ConfKind
    lines: Annotated[tuple[ConfLine, ...], Max(CONF_LINES)]
    stamp: Annotated[str, Max(32)] = ""


@dataclass(frozen=True)
class EnvLine:
    key: Annotated[str, Max(32)]
    value: Annotated[str, Max(1024)]


@dataclass(frozen=True)
class SlotEnvLine:
    """Строка окружения скрипта линка слота: как `EnvLine`, но значение длиннее —
    I1 интерфейса (теги и hex целого пакета) в 1024 знака не укладывается."""
    key: Annotated[str, Max(32)]
    value: Annotated[str, Max(SLOT_ENV_VALUE)]


@dataclass(frozen=True)
class Transfer:
    """Счётчики линка: байт принято и отправлено по всем пирам; линка нет — `present=False`."""
    present: bool
    rx: int
    tx: int


@dataclass(frozen=True)
class Script:
    """Итог прогона скрипта обвязки: удался ли, последняя строка-итог
    (`link: …`, `uplink: …`; скрипт снят по сроку — `HOW_TIMEOUT`) и хвост
    вывода для человека."""
    ok: bool
    how: Annotated[str, Max(64)]
    out: Annotated[str, Max(OUT_MAX)]


@dataclass(frozen=True)
class PairScript:
    """Итог скрипта линка пары: как `Script`, и значения, которые режим создал
    для второй стороны (`stage`, `rekey-stage`: ключи, PSK, обфускация) — вывод
    идёт вычищенным от ключей, значения — отдельно, по перечню и форме."""
    ok: bool
    how: Annotated[str, Max(64)]
    out: Annotated[str, Max(OUT_MAX)]
    values: Annotated[tuple[EnvLine, ...], Max(ENV_LINES)] = ()


# для подсказок типов на границе договора
__all__ = ["CONF_LINES", "ENV_LINES", "HOW_TIMEOUT", "OUT_MAX", "RSV_ARG", "ConfKind", "RsvMode", "SlotMode", "PairMode",
           "SLOT_ENV_VALUE", "ConfLine", "Conf", "EnvLine", "SlotEnvLine", "Script", "PairScript", "Transfer", "IfName",
           "Net4", "Port"]
