"""model.py — типы договора модуля unit."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.types import Max

UNIT_LINES = 16                          # строк окружения юнита одной правкой
GW_UNIT = "awg-link-gw.service"          # юнит обвязки шлюза: единственный, чьи строки правятся
UnitName = Annotated[str, Max(64)]       # имя юнита — из реестра core
EnvKey = Annotated[str, Max(48)]
EnvValue = Annotated[str, Max(1024)]
SECRET_MAX = 256                         # байт токена адаптера в дескрипторе (у Telegram — около 46)
Adapter = Literal["telegram"]            # адаптер части бота: сегодня один — Telegram
# итог включения адаптера: `kept` — новый файл принят, прежний убран; `restored` — прежний файл
# вернулся, юнит перезапущен; `off` — прежнего не было: адаптер выключен; `idle` — итога никто не
# ждал (повтор того же итога или итог без включения): ничего не тронуто
Settle = Literal["kept", "restored", "off", "idle"]


@dataclass(frozen=True)
class UnitState:
    """Состояние юнита со слов systemd: `ActiveState`, `UnitFileState`, `Result`;
    systemd не ответил — пусто."""
    active: Annotated[str, Max(32)]
    file_state: Annotated[str, Max(32)]
    result: Annotated[str, Max(32)]


@dataclass(frozen=True)
class UnitEnvLine:
    """Строка `Environment="KEY=value"` юнита: `present=False` — строки нет
    (в ответе — не было; в правке — снять)."""
    key: EnvKey
    value: EnvValue
    present: bool = True


@dataclass(frozen=True)
class UnitEnvPut:
    """Итог правки строк: менялся ли текст юнита и прежние строки названных
    ключей — для отката той же правкой."""
    changed: bool
    prev: Annotated[tuple[UnitEnvLine, ...], Max(UNIT_LINES)]


@dataclass(frozen=True)
class AdapterPut:
    """Итог записи файла адаптера: `prev` — прежний файл отложен до итога и вернётся
    по отказу (`adapter_settle(…, accepted=False)`); `False` — прежнего не было, и отказ
    выключит адаптер."""
    prev: bool
