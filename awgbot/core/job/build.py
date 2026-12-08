"""build.py — сборка модуля job: чтения итогов над реестром заданий службы хоста."""
from __future__ import annotations

from awgbot.core.job import api
from awgbot.core.job.ops import JobReads
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    return Built("job", api.Api, JobReads(base.jobs), served=api.SERVED)
