"""serves.py — исполнения портов нижних модулей и свои исполнения «соседа в роли нет».

Порты нижних (поверхность — ровно протокол нижнего), строятся над `Api`, который отдала `migration/build.py`
(над чужим объектом — отказ сборки):
- `Relocation` — `devices.Relocation`: окно переезда глазами устройств (новое устройство заводится парой и
  спискам жить новой записью, пока переезд идёт; завершён и ждёт перезапуска — выдача держится) и двойник новому
  устройству окна;
- `Window` — `peers.Window`: переезд завершён и ждёт перезапуска — замер живости прежнего основного не нужен;
- `Generation` — `configs.Generation`: идентификатор протокола пиров интерфейса окна (и интерфейса, ставшего
  основным, до перезапуска) — поставки.

Свои порты «соседа нет» (роль без пары серверов): `NoHold` — пара не мешает никогда; `NoRestarts` — паузу ставить
некому.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId
from awgbot.agent.configs.model import ProtocolId
from awgbot.agent.devices.model import Relocating
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.migration.api import Api
from awgbot.agent.migration.model import Held
from awgbot.agent.migration.ops import Migration
from awgbot.proto.types import IfName


def _own(api: Api) -> Migration:
    if not isinstance(api, Migration):
        raise AssemblyError("migration ports: executor of another assembly")
    return api


class Relocation:
    def __init__(self, migration: Api) -> None:
        self._m = _own(migration)

    def state(self) -> Relocating:
        return self._m._relocating()

    def twin(self, device: DeviceId) -> DeviceId:
        return self._m._twin(device)


class Window:
    def __init__(self, migration: Api) -> None:
        self._m = _own(migration)

    def restart_pending(self) -> bool:
        return self._m._restart_pending()


class Generation:
    def __init__(self, migration: Api) -> None:
        self._m = _own(migration)

    def protocol_id(self, iface: IfName) -> ProtocolId | None:
        got = self._m._protocol_id(iface)
        return None if got is None else got


class NoHold:
    def held(self) -> Held | None:
        return None


class NoRestarts:
    def ahead(self) -> None:
        return None

    def cancelled(self) -> None:
        return None


__all__ = ["Generation", "NoHold", "NoRestarts", "Relocation", "Window"]
