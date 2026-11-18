"""build.py — сборка модуля host: порт sshd, факты о хосте, замеры, поколение AWG (в сборке
гостевой зоны тот же модуль отвечает только `boot` и `metrics` — перечень `core/guest.py`)."""
from __future__ import annotations

from awgbot.core.host import api
from awgbot.core.host.ops import HostOps
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    return Built("host", api.Api, HostOps(base.host, base.jobs, scripts=base.paths.scripts,
                                          data_dir=base.paths.agent_data, scale=base.scale))
