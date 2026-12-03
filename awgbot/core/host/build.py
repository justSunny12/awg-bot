"""build.py — сборка модуля host: порт sshd, факты о хосте, замеры, поколение AWG."""
from __future__ import annotations

import posixpath

from awgbot.core.host import api
from awgbot.core.host._res import AWG_STATE, SOCKET_DROPIN, SSHD_CONFIG, SSHD_DROPIN_DIR
from awgbot.core.host.ops import HostOps
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    return Built("host", api.Api, HostOps(base.host, base.jobs, scripts=base.paths.scripts,
                                          data_dir=base.paths.agent_data, scale=base.scale),
                 staged=base.dirs(posixpath.dirname(SSHD_CONFIG), SSHD_DROPIN_DIR, posixpath.dirname(SOCKET_DROPIN),
                                  posixpath.dirname(AWG_STATE)))
