"""serves.py — исполнения портов нижних модулей и исполнения своих портов «соседа в роли нет».

Порты нижних (поверхность — ровно протокол нижнего):
- `Owners` — `access.Owners`: профиль участника (над `users.of_participant`), переданные профилю
  устройства с владельцами и стороны устройства — для проверок прав; зовётся под снимком проверки;
- `Handovers` — `identity.Completes` назначения `holder`: принятый код передачи делает предъявившего
  держателем устройства и его пары (бывшая операция `devices.claimed`, тело — `_handover.claimed`);
- `Dependents` — `users.Dependents`: устройства, которые уходящий профиль держал, возвращаются
  владельцам.
Тела у них — части исполнителя этого модуля (транзакция, замок, слова): исполнение строится над
`Api`, который отдала `devices/build.py`, и с чужим исполнителем не собирается.

Свои порты «соседа нет»:
- `NoReserved` — роль без слотов: адресов, которым доверяют шлюзы, нет;
- `NoRelocation` — роль без переезда: окно закрыто, двойников не рождают.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId, HeldRef, Name, ParticipantId, ProfileId
from awgbot.agent.devices import _handover
from awgbot.agent.devices._core import Core
from awgbot.agent.devices.api import Api
from awgbot.agent.devices.model import Relocating
from awgbot.agent.devices.ops import Devices
from awgbot.agent.identity.model import Claimed
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.users.model import Leaving
from awgbot.proto.types import Addr4


def _core(api: Api) -> Core:
    if not isinstance(api, Devices):
        raise AssemblyError("исполнения портов devices — только над модулем devices этой сборки")
    return api._core                                     # общее исполнителя и исполнений портов — внутри пакета


class Owners:
    def __init__(self, devices: Api) -> None:
        self._core = _core(devices)

    def profile_of(self, participant: ParticipantId) -> tuple[ProfileId | None, ProfileId | None, Name]:
        owned = self._core.users.of_participant(participant)
        return owned.own, owned.guest, owned.name

    def held(self, holder: ProfileId) -> list[HeldRef]:
        core = self._core
        show_new = core.relocation.get().state().show_new
        return [HeldRef(device=int(r["id"]), owner=int(r["client_id"])) for r in core.store.held(holder, show_new)]

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        row = self._core.store.get(device)
        if row is None:
            return None, None
        holder = row["holder_client_id"]
        return int(row["client_id"]), None if holder is None else int(holder)


class Handovers:
    def __init__(self, devices: Api) -> None:
        self._core = _core(devices)

    def __call__(self, claimed: Claimed) -> None:
        _handover.claimed(self._core, claimed)


class Dependents:
    def __init__(self, devices: Api) -> None:
        self._core = _core(devices)

    def profile_leaving(self, profile: ProfileId, why: Leaving, heir: ProfileId | None) -> None:
        _handover.holders_leaving(self._core, profile)


class NoReserved:
    def __call__(self) -> set[Addr4]:
        return set()


class NoRelocation:
    def state(self) -> Relocating:
        return Relocating(open=False, show_new=False, restart_pending=False)

    def twin(self, device: DeviceId) -> DeviceId:
        raise AssemblyError("переезда в роли нет — двойников не рождают")


__all__ = ["Dependents", "Handovers", "NoRelocation", "NoReserved", "Owners"]
