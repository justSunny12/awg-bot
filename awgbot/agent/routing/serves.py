"""serves.py — исполнения портов, которые модуль routing ставит нижним, и свои порты «соседа в роли нет».

Порты нижних (строятся над `Api`, который отдала `routing/build.py`; `AssemblyError` иначе):
- `Traffic` — `slots.Traffic`: какой слот шлюза несёт трафик, слот уходит (увести трафик), номер слота меняет
  хозяина (строка слота и ключи несущего и удержания, называющие его, — прочь, в транзакции слотов);
- `Policy` — `slots.Policy`: таблица и правило слота;
- `Dependents` — `users.Dependents`: уходящий профиль — его личный список и разрешение наследнику (дубли не
  задваиваются), а нет наследника — прочь; отложенное слово о его разрешении — прочь (говорить некому, наследнику
  о переходе не говорилось и прежде); в транзакции снятия, удаление не отказывает;
- `Lifecycle` — `devices.Lifecycle`: рождение двойника окна переезда — переключатель исходной записи (как
  в 4.2.0: двойник наследует признак доступа); уход записи — её строка прочь (финал переезда — решение
  остаётся за двойником, отмена — за исходной; с архивом и без — одно: истории у переключателя нет); смена
  владельца — ничего (значение решает разрешение нового владельца), выход из слота шлюза — тоже;
- `Links` — `traffic.Links`: состав учёта трафика через шлюзы.

"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices.model import Moving
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.access import told
from awgbot.agent.routing.api import Api
from awgbot.agent.routing.ops import Routing
from awgbot.agent.routing.store import ACTIVE, HOLD
from awgbot.agent.slots.model import SlotId, SlotRoute
from awgbot.agent.users.model import Leaving
from awgbot.proto.types import IfName, Net4


def _core(api: Api) -> Core:
    if not isinstance(api, Routing):
        raise AssemblyError("исполнения портов routing — только над модулем routing этой сборки")
    return api._core                                     # общее исполнителя и исполнений портов — внутри пакета


class Traffic:
    def __init__(self, routing: Api) -> None:
        self._api: Final = routing
        _core(routing)

    def active(self) -> SlotId | None:
        return self._api.active().slot

    def release(self, slot: SlotId) -> None:
        self._api.release(slot)

    def forget(self, slot: SlotId) -> None:
        # без замков модуля: такт держит замок переключения и ждёт базу, а уход записи устройства держит базу —
        # замок здесь встал бы навстречу; память процесса не трогается — откат транзакции слотов её бы не вернул
        store = _core(self._api).store
        n = str(int(slot))
        with store.tx():
            store.slot_drop(int(slot))
            for key in (ACTIVE, HOLD):
                if store.get(key) == n:
                    store.put(key, "")

    def mark(self) -> int:
        return _core(self._api).fwmark()

    def on(self) -> bool:
        return _core(self._api).on()


class Policy:
    def __init__(self, routing: Api) -> None:
        self._api: Final = routing
        _core(routing)

    def put(self, route: SlotRoute) -> None:
        self._api.slot_policy_put(route)


class Dependents:
    def __init__(self, routing: Api) -> None:
        self._core: Final = _core(routing)

    def profile_leaving(self, profile: ProfileId, why: Leaving, heir: ProfileId | None) -> None:
        store = self._core.store
        with store.tx():
            if heir is not None:
                store.domains_move(int(profile), int(heir))
                if int(profile) in store.granted():
                    store.grant_put(int(heir), self._core.clock.moment())
            else:
                store.domains_clear(int(profile))
            store.grant_drop(int(profile))
            told.forget(self._core, int(profile))


class Lifecycle:
    def __init__(self, routing: Api) -> None:
        self._core: Final = _core(routing)

    def device_born(self, device: DeviceId, profile: ProfileId) -> None:
        c = self._core
        pair = c.devices.pair(device)
        if len(pair) < 2 or pair[0].twin_of is None:
            return                                       # новое устройство: строку заведёт сверка
        got = c.store.switches().get(int(pair[1].id))
        if got is not None:
            c.store.switch_put(int(device), got)

    def device_moved(self, device: DeviceId, donor: ProfileId, why: Moving) -> None:
        return None

    def device_leaving(self, device: DeviceId, archive: bool) -> None:
        self._core.store.switch_drop(int(device))

    def slot_left(self, device: DeviceId) -> None:
        return None


class Links:
    def __init__(self, routing: Api) -> None:
        self._core: Final = _core(routing)

    def rf_links(self) -> list[IfName]:
        c = self._core
        rows = c.slots.list()
        if not rows:
            return []
        out = [IfName(str(s.link)) for s in rows]
        base = c.slots.base_link()
        if base is not None:
            out.insert(0, IfName(str(base)))
        return list(dict.fromkeys(out))

    def rf_on(self) -> bool:
        return self._core.slots.base_link() is not None and self._core.on()

    def subnets(self) -> list[Net4]:
        return [Net4(str(i.subnet)) for i in self._core.peers.ifaces()]


__all__ = ["Dependents", "Lifecycle", "Links", "Policy", "Traffic"]
