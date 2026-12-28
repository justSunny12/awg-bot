"""serves.py — исполнения портов, которые модуль slots ставит нижним.

Строятся только над `Api`, который отдала `slots/build.py` (над чужим объектом — `AssemblyError`):
- `Reserved` — `devices.Reserved`: адреса устройств администратора, которым ещё доверяют шлюзы (по их снимкам),
  — освободившийся адрес не выдаётся другому устройству (`slots.trusted_addresses`);
- `Lan` — `configs.Lan`: адреса в туннеле локальных сетей всех слотов — конфигу устройства администратора
  (`slots.lan_twins`; пространство выключено или неисправно — пусто);
- `Lifecycle` — `devices.Lifecycle` (в транзакции записи устройства): `device_leaving` — уход записи устройства
  слота: запись — половина пары переезда, а вторая остаётся (`twin_keep` снимает исходную, `forget` — одну запись),
  — слот переходит на остающуюся запись пары (шлюз тот же; иначе остающаяся запись с признаком шлюза осталась бы без
  слота и её нельзя было бы снять); пары нет или уходят обе записи — строка и ключи слота снимаются, как при
  `remove`, без шагов службы хоста, а линк убирает такт `slots.links` после коммита; запись — не
  устройство слота — ничего. `device_born`, `device_moved` — ничего: запись устройства слоту в эти минуты не нужна;
  `slot_left` — ничего: из слота её вывели сами слоты
  (переезд слота на двойника — `slots.device_put` от модуля переезда);
- `Sources` — `notify.eventq.Sources`: имя шлюза слота (имя записи устройства), подпись места и момент заведения
  слота — простой форме события шлюза в очереди сервера (письмо, строка терминала); слота нет — `None`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.devices.model import Moving
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.slots import _remove, _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.api import Api
from awgbot.agent.slots.ops import Slots
from awgbot.proto.types import Addr4, Net4


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, Slots):
        raise AssemblyError("исполнения портов slots — только над модулем slots этой сборки")
    return api._ctx                                      # общее исполнителя и исполнений портов — внутри пакета


class Reserved:
    def __init__(self, slots: Api) -> None:
        _ctx(slots)
        self._api: Final = slots

    def __call__(self) -> set[Addr4]:
        return set(self._api.trusted_addresses())


class Lan:
    def __init__(self, slots: Api) -> None:
        _ctx(slots)
        self._api: Final = slots

    def nets(self) -> list[Net4]:
        return list(self._api.lan_twins())


class Lifecycle:
    def __init__(self, slots: Api) -> None:
        self._ctx: Final = _ctx(slots)

    def device_born(self, device: DeviceId, profile: ProfileId) -> None:
        return None

    def device_moved(self, device: DeviceId, donor: ProfileId, why: Moving) -> None:
        return None

    def device_leaving(self, device: DeviceId, archive: bool) -> None:
        _remove.leaving(self._ctx, device, archive)

    def slot_left(self, device: DeviceId) -> None:
        return None


class Sources:
    def __init__(self, slots: Api) -> None:
        self._ctx: Final = _ctx(slots)

    def name(self, slot: int) -> tuple[str, str, str] | None:
        c = self._ctx
        with c.store.snapshot():
            row = c.store.rows.get(int(slot))
            if row is None:
                return None
            return _slot.device_name(c, row.device), row.label, row.created_at


__all__ = ["Lan", "Lifecycle", "Reserved", "Sources"]
