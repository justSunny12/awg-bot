"""serves.py — исполнение порта нижнего модуля и исполнения своих портов «пары нет».

Порт нижнего: `Rider` — `slots.Rider` семейства `restore`: копия сервера, присланная в чат бота шлюза,
едет частями каналом слота; сборка, осмотр и ответ `rst_done` — `_relay`. Строится над `Api`, который
отдала `backups/build.py`: над чужим объектом — отказ сборки (`AssemblyError`).

Свои порты «пары нет» (роли без пары серверов): `NoHold` — пара не мешает никогда; `NoPair` — линка
пары нет, приглашения нет, отпечаток пуст.
"""
from __future__ import annotations

from typing import Final, Literal, Mapping, Sequence

from awgbot.agent.backups.api import Api
from awgbot.agent.backups.model import Held
from awgbot.agent.backups.ops import Backups
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.slots.model import SlotId, Version
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.types import IfName


def _own(api: Api) -> Backups:
    if not isinstance(api, Backups):
        raise AssemblyError("backups ports: executor of another assembly")
    return api


class Rider:
    family: Literal["upd", "quorum", "restore", "u42"] = "restore"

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


class NoHold:
    def held(self) -> Held | None:
        return None


class NoPair:
    def link(self) -> IfName | None:
        return None

    def invite_live(self) -> bool:
        return False

    def print(self) -> str:
        return ""


__all__ = ["NoHold", "NoPair", "Rider"]
