"""serves.py — исполнение портов нижних модулей.

Порты нижних: `Rider` — `slots.Rider` семейства `restore`: копия сервера, присланная в чат бота шлюза,
едет частями каналом слота; сборка, осмотр и ответ `rst_done` — `_relay`. `Provisioning` — `routing.Provisioning`:
просьба итога восстановления развернуть обвязку доступа через шлюзы ещё не снята тактом
`backups.restore_provision` (ключ `restore_provision`). Строятся над `Api`, который отдала
`backups/build.py`: над чужим объектом — отказ сборки (`AssemblyError`).
"""
from __future__ import annotations

from typing import Final, Literal, Mapping, Sequence

from awgbot.agent.backups.api import Api
from awgbot.agent.backups.ops import Backups
from awgbot.agent.backups.store import PROVISION
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.types import Version


def _own(api: Api) -> Backups:
    if not isinstance(api, Backups):
        raise AssemblyError("backups ports: executor of another assembly")
    return api


class Rider:
    family: Literal["upd", "restore"] = "restore"

    def __init__(self, backups: Api) -> None:
        self._relay: Final = _own(backups)._relay

    def opened(self, slot: SlotId, version: Version) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        return ()

    def word(self, slot: SlotId, msg: Message) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        return self._relay.word(int(slot), msg)

    def snapshot(self, slot: SlotId, snap: Snapshot) -> None:
        return None

    def closed(self, slot: SlotId) -> None:
        self._relay.closed(int(slot))


class Provisioning:
    def __init__(self, backups: Api) -> None:
        self._store: Final = _own(backups)._ctx.store

    def pending(self) -> bool:
        return self._store.get(PROVISION) == "1"


__all__ = ["Provisioning", "Rider"]
