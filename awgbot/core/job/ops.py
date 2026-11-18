"""ops.py — исполнение чтений модуля job над общим реестром заданий (`core/os/jobs.py`)."""
from __future__ import annotations

from typing import Final

from awgbot.core.job.model import Job, JobId
from awgbot.core.os.jobs import Jobs


class JobReads:
    def __init__(self, jobs: Jobs) -> None:
        self._jobs: Final = jobs

    def wait(self, id: JobId, seconds: int) -> Job:
        return self._jobs.wait(id, seconds)

    def running(self) -> tuple[Job, ...]:
        return self._jobs.running()
