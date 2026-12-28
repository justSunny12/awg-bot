"""serves.py — исполнения портов нижних модулей и исполнение своего порта «соседа в роли нет».

Порты нижних (поверхность — ровно протокол нижнего; тела — `_life.py`):
- `Lifecycle` — `devices.Lifecycle`: причины записи при рождении, смене владельца и снятии; выход из слота
  шлюза причин не меняет — их сняло вхождение в него (`Blocking.lift_all`);
- `Blocking` — `devices.Blocking`: закрыто ли администратором передаваемое, своя блокировка владельца — прочь,
  у ставшего шлюзом — все причины прочь;
- `Dependents` — `users.Dependents`: эпизод блокировки уходящего профиля — в историю, причины прочь.
Не отказывают из-за своих данных — убирают их. Строятся над `Api`, который отдала `blocks/build.py`:
тела — части исполнителя этого модуля (запись, адрес после коммита).
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks import _life
from awgbot.agent.blocks._bits import reasons_of
from awgbot.agent.blocks._core import Core
from awgbot.agent.blocks.api import Api
from awgbot.agent.blocks.ops import Blocks
from awgbot.agent.devices.model import ByAdmin, Moving
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.users.model import Leaving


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

    def slot_left(self, device: DeviceId) -> None:
        return None


class Blocking:
    """`devices.Blocking`: ручные причины — как их видит владелец; своя снимается молча."""

    def __init__(self, blocks: Api) -> None:
        self._core = _core(blocks)

    def by_admin(self, device: DeviceId) -> ByAdmin | None:
        pair = self._core.pair(device)
        reasons = reasons_of(self._core.store.device(pair[0].id)) if pair else []
        if "admin_notified" in reasons:
            return "shown"
        return "hidden" if "admin_silent" in reasons else None

    def lift_own(self, device: DeviceId) -> None:
        self._core.device_put(device, "user", False)

    def lift_all(self, device: DeviceId) -> None:
        _life.gateway(self._core, device)


class Dependents:
    def __init__(self, blocks: Api) -> None:
        self._core = _core(blocks)

    def profile_leaving(self, profile: ProfileId, why: Leaving, heir: ProfileId | None) -> None:
        _life.profile_leaving(self._core, profile, why)


__all__ = ["Blocking", "Dependents", "Lifecycle"]
