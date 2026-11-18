"""serves.py — исполнения портов нижних модулей и исполнение своего порта «соседа в роли нет».

Порты нижних (поверхность — ровно протокол нижнего; тела — `_life.py`):
- `Lifecycle` — `devices.Lifecycle`: причины записи при рождении, смене владельца и снятии;
- `Dependents` — `users.Dependents`: эпизод блокировки уходящего профиля — в историю, причины прочь.
Не отказывают из-за своих данных — убирают их. Строятся над `Api`, который отдала `blocks/build.py`:
тела — части исполнителя этого модуля (запись, адрес после коммита).

Свой порт «соседа нет»: `NotFollowing` — роль без пары серверов: сервер никогда не следует за вторым,
ядро сверяется с базой.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks import _life
from awgbot.agent.blocks._core import Core
from awgbot.agent.blocks.api import Api
from awgbot.agent.blocks.ops import Blocks
from awgbot.agent.devices.model import Moving
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.users.model import Leaving
from awgbot.proto.types import Addr4


def _core(api: Api) -> Core:
    if not isinstance(api, Blocks):
        raise AssemblyError("исполнения портов blocks — только над модулем blocks этой сборки")
    return api._core                                     # общее исполнителя и исполнений портов — внутри пакета


class Lifecycle:
    def __init__(self, blocks: Api) -> None:
        self._core = _core(blocks)

    def device_born(self, device: DeviceId, profile: ProfileId) -> None:
        _life.born(self._core, device, profile)

    def device_moved(self, device: DeviceId, donor: ProfileId, why: Moving) -> None:
        _life.moved(self._core, device, donor, why)

    def device_leaving(self, device: DeviceId, archive: bool) -> None:
        _life.leaving(self._core, device, archive)


class Dependents:
    def __init__(self, blocks: Api) -> None:
        self._core = _core(blocks)

    def profile_leaving(self, profile: ProfileId, why: Leaving, heir: ProfileId | None) -> None:
        _life.profile_leaving(self._core, profile, why)


class NotFollowing:
    def blocks(self) -> list[Addr4] | None:
        return None


__all__ = ["Dependents", "Lifecycle", "NotFollowing"]
