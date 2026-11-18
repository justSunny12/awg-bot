"""serves.py — исполнения портов нижних модулей и исполнение своего порта «соседа в роли нет».

Порты нижних (поверхность — ровно протокол нижнего):
- `Lifecycle` — `devices.Lifecycle`: строки счётчиков ленивые — рождению и смене владельца записывать
  нечего, кроме двойника переезда: он рождается с пределом первой записи пары; при снятии записи предел
  (не нулевой) — в историю, строки счётчиков и баз опроса прочь (без архива — устройства не было); у
  половины пары переезда расход сначала переносится второй записи;
- `Dependents` — `users.Dependents`: квота уходящего профиля — в историю и прочь (наследнику нечего).
Не отказывают из-за своих данных — убирают их. Строятся над `Api`, который отдала `traffic/build.py`:
тела — закрытые части исполнителя этого модуля.

Свой порт «соседа нет»: `NoReplica` — роль без пары серверов: журналу данных пары говорить некому.
"""
from __future__ import annotations

from typing import Sequence

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices.model import Moving
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.traffic.api import Api
from awgbot.agent.traffic.model import Delta, Ym
from awgbot.agent.traffic.ops import Traffic
from awgbot.agent.users.model import Leaving


def _own(api: Api) -> Traffic:
    if not isinstance(api, Traffic):
        raise AssemblyError("traffic ports: executor of another assembly")
    return api


class Lifecycle:
    def __init__(self, traffic: Api) -> None:
        self._traffic = _own(traffic)

    def device_born(self, device: DeviceId, profile: ProfileId) -> None:
        self._traffic._device_born(device)

    def device_moved(self, device: DeviceId, donor: ProfileId, why: Moving) -> None:
        return None                                      # счётчики и предел — за записью, не за владельцем

    def device_leaving(self, device: DeviceId, archive: bool) -> None:
        self._traffic._device_leaving(device, archive)


class Dependents:
    def __init__(self, traffic: Api) -> None:
        self._traffic = _own(traffic)

    def profile_leaving(self, profile: ProfileId, why: Leaving, heir: ProfileId | None) -> None:
        self._traffic._profile_leaving(profile, why)


class NoReplica:
    def noted(self, rows: Sequence[Delta]) -> None:
        return None

    def month_reset(self, month: Ym) -> None:
        return None

    def period_reset(self, profile: ProfileId) -> None:
        return None

    def merged(self, source: DeviceId, target: DeviceId) -> None:
        return None


__all__ = ["Dependents", "Lifecycle", "NoReplica"]
