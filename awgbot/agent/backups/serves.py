"""serves.py — исполнение портов нижних модулей.

Порт нижнего: `Provisioning` — `routing.Provisioning`:
просьба итога восстановления развернуть обвязку доступа через шлюзы ещё не снята тактом
`backups.restore_provision` (ключ `restore_provision`). Строятся над `Api`, который отдала
`backups/build.py`: над чужим объектом — отказ сборки (`AssemblyError`).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.backups.api import Api
from awgbot.agent.backups.ops import Backups
from awgbot.agent.backups.store import PROVISION
from awgbot.agent.kernel.wiring import AssemblyError


def _own(api: Api) -> Backups:
    if not isinstance(api, Backups):
        raise AssemblyError("backups ports: executor of another assembly")
    return api




class Provisioning:
    def __init__(self, backups: Api) -> None:
        self._store: Final = _own(backups)._ctx.store

    def pending(self) -> bool:
        return self._store.get(PROVISION) == "1"


__all__ = ["Provisioning"]
