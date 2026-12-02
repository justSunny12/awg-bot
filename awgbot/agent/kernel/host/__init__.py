"""host — клиент службы хоста в ядре агента: `HostClient`, ожидание задания, отказ одной формы."""
from __future__ import annotations

from .client import CONNECTIONS, Flight, HostClient
from .errors import HostRefused, api_error, later, refusal, unsettled, unsure
from .job import wait

__all__ = ["CONNECTIONS", "Flight", "HostClient", "HostRefused", "api_error", "later", "refusal", "unsettled", "unsure", "wait"]
