"""model.py — типы договора модуля job."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from awgbot.proto.types import Max

JOB_ID = 16                              # знаков в номере задания (hex)
KIND = 32                                # знаков в виде задания
OUT_MAX = 4000                           # знаков вывода задания в итоге
WAIT_MAX = 50                            # с — чтение ждёт итога не дольше (класс «применение» — 60)
JobId = Annotated[str, Max(JOB_ID)]


@dataclass(frozen=True)
class Started:
    """Ответ операции, которой положено задание: его номер."""
    job: JobId


@dataclass(frozen=True)
class Job:
    """Задание со слов core: идёт ли ещё, удалось ли, строка-итог и хвост вывода.
    Пока идёт — `ok` ложь, `how` и `out` пусты."""
    id: JobId
    kind: Annotated[str, Max(KIND)]
    done: bool
    ok: bool
    how: Annotated[str, Max(64)]
    out: Annotated[str, Max(OUT_MAX)]
