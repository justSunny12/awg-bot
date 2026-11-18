"""host — клиент службы хоста в ядре агента: `HostClient`, ожидание задания, отказ одной формы."""
from __future__ import annotations

from .client import CONNECTIONS, HostClient
from .errors import HostCode, HostRefusal, HostRefused, api_error, later, refusal
from .job import wait

__all__ = ["CONNECTIONS", "HostClient", "HostCode", "HostRefusal", "HostRefused", "api_error", "later", "refusal",
           "wait"]
