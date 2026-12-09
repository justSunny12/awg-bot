"""model.py — типы договора модуля update: установка выпуска, её служебные команды и запуск
восстановления из резервной копии.

Коды отказов `denied` (проверка подписи, выпуск старше установленного, файл
восстановления) — в `core/model.py` (`DeniedWhy`); занятость — `busy` (`BusyWhy`: `update`,
`job`); слова по ним — у бота.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, get_args

from awgbot.core.job.model import JobKind
from awgbot.proto.types import Max, Min, Moment

ARCHIVE_MAX: Final = 256 << 20           # байт архива поставки: настоящий — десятки мегабайт
SIG_MAX: Final = 1024                    # байт файла подписи: пять коротких полей (тот же предел, что у `core/verify.py`)
HOLD: Final = 16                         # знаков в шаге набора — столько читает установщик
PATH_MAX: Final = 256                    # знаков в пути файла копии: каталог копий и имя файла
Hold = Annotated[str, Max(HOLD)]         # шаг набора: латиница и цифры; пусто — не шаг набора
Sha256 = Annotated[str, Min(64), Max(64)]    # sha256 строчными hex
SigText = Annotated[str, Max(SIG_MAX)]   # текст файла подписи; пусто — подписи у выпуска нет
Version = Annotated[str, Max(32)]        # строка версии из архива, как её читает проверка подписи (`core/verify.py`)
HostPath = Annotated[str, Max(PATH_MAX)]  # полный путь файла на хосте; пусто — файла нет
UnitId = Annotated[str, Max(64)]         # имя временного юнита, который поставила служба хоста
PrevState = Literal["none", "pending", "kept", "dropped", "busy"]   # итог уборки снимка прежних данных
# после постановки юнита установки, отката или восстановления служба хоста ждёт, пока установщик возьмёт
# замок установки (живой pid в его отметке), не дольше этого, и смотрит отметку с этим шагом
LOCK_SEEN_S: Final = 10.0
LOCK_POLL_S: Final = 0.2
KINDS: Final = len(get_args(JobKind))    # видов заданий: каждый идёт не больше чем одним заданием


@dataclass(frozen=True)
class Accepted:
    """Архив принят, установщик запущен: версия из архива, его sha256 (посчитан на месте)
    и принят ли он по подписи (`False` — в поставке ещё нет ключей, архив принят по sha256,
    названному агентом)."""
    version: Version
    sha256: Sha256
    signed: bool


@dataclass(frozen=True)
class PrevData:
    """Снимок данных прежней версии после уборки по сроку: `none` — снимка нет; `pending` —
    обновление ещё не зафиксировано; `kept` — хранится до `until`; `dropped` — убран этим
    вызовом; `busy` — идёт обновление, фиксация или откат (уборка — в следующий раз).
    `version` — версия, чьи данные в снимке (пусто — снимка нет либо версия в нём не
    записана)."""
    state: PrevState
    version: Version
    until: Moment | None                           # только у `kept`


@dataclass(frozen=True)
class UpdateState:
    """Два факта на момент вызова. `busy` — занятость установки: идёт установка, фиксация,
    откат или восстановление (замок установки держит живой процесс либо архив как раз
    проверяется и уходит юниту); постоянный признак: по нему отказывают подключение шлюза,
    смена ключей линка, ход набора и обновление из чата; от заданий не зависит. `jobs` — виды
    идущих заданий службы хоста (пусто — нет). Начать установку можно, когда `not busy and
    not jobs`."""
    busy: bool
    jobs: Annotated[tuple[JobKind, ...], Max(KINDS)] = ()


__all__ = ["ARCHIVE_MAX", "SIG_MAX", "HOLD", "PATH_MAX", "Hold", "Sha256", "SigText", "Version", "HostPath", "UnitId",
           "PrevState", "LOCK_SEEN_S", "LOCK_POLL_S", "KINDS", "Accepted", "PrevData", "UpdateState"]
