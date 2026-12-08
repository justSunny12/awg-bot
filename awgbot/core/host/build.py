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
                 staged=base.dirs(posixpath.dirname(AWG_STATE)),
                 # каталоги sshd и systemd — общие: уборке там — только свои имена; в `sshd_config.d`
                 # порт правится в любом `*.conf`, который там лежит
                 owned=base.own(SSHD_CONFIG, f"{SSHD_DROPIN_DIR}/*.conf", SOCKET_DROPIN), served=api.SERVED)
