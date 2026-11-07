"""api.py — договор модуля job: итоги заданий core."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.job.model import WAIT_MAX, Job, JobId
from awgbot.proto.ops import read
from awgbot.proto.types import Max, Min


class Api(Protocol):
    @read(time="apply")
    def wait(self, id: JobId, seconds: Annotated[int, Min(0), Max(WAIT_MAX)]) -> Job:
        """Итог задания: готов — сразу; нет — ждать до `seconds` (не дольше
        класса), затем ответ «идёт» (`done` ложь). Задания с таким номером нет
        или итог старше часа — `invalid{id: unknown}`."""

    @read
    def running(self) -> tuple[Job, ...]:
        """Задания, которые идут сейчас (без итогов)."""
