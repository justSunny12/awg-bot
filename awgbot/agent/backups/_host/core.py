"""core.py — сторона хоста модуля backups над клиентом службы хоста."""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.agent.kernel.host import HostClient
from awgbot.core.files import api as files_api
from awgbot.core.update import api as update_api
from awgbot.core.update.model import HostPath
from awgbot.proto.types import Fd, IfName

BACKUP_SET: Final = "backup"


class Core:
    def __init__(self, host: HostClient) -> None:
        self._files: Final = host.of("files", files_api.Api)
        self._update: Final = host.of("update", update_api.Api)

    def export(self, main: str, links: Sequence[str], windows: Sequence[str]) -> Fd:
        return self._files.export(BACKUP_SET, IfName(main), tuple(IfName(x) for x in links),
                                  tuple(IfName(x) for x in windows))

    def restore(self, copy: str) -> str:
        return str(self._update.restore(HostPath(copy)))

    def installing(self) -> bool:
        return bool(self._update.state().busy)


__all__ = ["BACKUP_SET", "Core"]
