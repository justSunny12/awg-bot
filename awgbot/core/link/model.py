"""model.py — типы договора модуля link."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.types import IfName, Max, Net4, Port

CONF_LINES = 64                          # строк конфига интерфейса
ENV_LINES = 24                           # добавок к окружению скрипта
OUT_MAX = 4000                           # знаков вывода скрипта в ответе
ConfKind = Literal["link", "uplink", "rsvlink"]   # вид конфига по белому списку gw-wg-allow.list
RsvMode = Literal["status", "reassert", "open", "close", "down", "remove", "tg"]   # режимы скрипта линка к резерву
RSV_ARG = 1024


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
class Transfer:
    """Счётчики линка: байт принято и отправлено по всем пирам; линка нет — `present=False`."""
    present: bool
    rx: int
    tx: int


@dataclass(frozen=True)
class Script:
    """Итог прогона скрипта обвязки: удался ли, последняя строка-итог
    (`link: …`, `uplink: …`) и хвост вывода для человека."""
    ok: bool
    how: Annotated[str, Max(64)]
    out: Annotated[str, Max(OUT_MAX)]


# для подсказок типов на границе договора
__all__ = ["CONF_LINES", "ENV_LINES", "OUT_MAX", "RSV_ARG", "ConfKind", "RsvMode", "ConfLine", "Conf", "EnvLine", "Script", "Transfer", "IfName",
           "Net4", "Port"]
