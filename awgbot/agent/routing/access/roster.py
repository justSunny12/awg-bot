"""roster.py — одним снимком: администратор, разрешения, переключатели и все записи устройств — то, из чего
считаются субъекты, их переключатели и наборы адресов."""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.devices.model import Device
from awgbot.agent.routing._core import Core


@dataclass(frozen=True)
class Roster:
    admin: int | None
    granted: frozenset[int]
    switches: dict[int, bool]
    devices: list[Device]

    def allowed(self, owner: int) -> bool:
        """Владельцу разрешено сейчас: выдано администратором либо это профиль администратора."""
        return (self.admin is not None and int(owner) == self.admin) or int(owner) in self.granted

    def value(self, d: Device) -> bool:
        """Переключатель записи: строка; нет её — строка пары; нет и её — «владельцу разрешено сейчас»."""
        got = self.switches.get(int(d.id))
        if got is None and d.pair is not None:
            got = self.switches.get(int(d.pair))
        return self.allowed(d.profile) if got is None else got

    @staticmethod
    def subject_of(d: Device) -> int:
        return int(d.holder) if d.holder is not None else int(d.profile)

    def subject_devices(self, profile: int) -> list[Device]:
        """Видимые записи субъекта, кроме слотов шлюзов, с разрешением владельца: свои непереданные, затем
        удерживаемые."""
        rows = [d for d in self.devices if d.visible and not d.gateway and self.subject_of(d) == int(profile)
                and self.allowed(d.profile)]
        return sorted(rows, key=lambda d: (d.holder is not None, str(d.created_at), int(d.id)))

    def lent(self, profile: int) -> list[Device]:
        return [d for d in self.devices if d.visible and int(d.profile) == int(profile) and d.holder is not None]

    def allowed_for(self, profile: int) -> bool:
        """Разрешено ли профилю: своё разрешение либо держит устройства разрешённого владельца."""
        if self.allowed(profile):
            return True
        return any(d.holder is not None and int(d.holder) == int(profile) and self.allowed(d.profile)
                   for d in self.devices)

    def subjects(self) -> list[int]:
        """Профили с разрешённым доступом: разрешённые и держатели устройств разрешённых владельцев."""
        out = set(self.granted)
        if self.admin is not None:
            out.add(self.admin)
        out |= {int(d.holder) for d in self.devices if d.holder is not None and self.allowed(d.profile)}
        return sorted(out)

    def find(self, device: int) -> Device | None:
        return next((d for d in self.devices if int(d.id) == int(device)), None)

    def pair_of(self, d: Device) -> list[Device]:
        """Запись и её пара переезда (переключатель парный: в окне переезда трафик ещё идёт со старого адреса)."""
        out = [d]
        if d.pair is not None:
            other = self.find(int(d.pair))
            if other is not None:
                out.append(other)
        return out


def load(c: Core) -> Roster:
    admin = c.users.admin()
    with c.store.snapshot():
        granted = c.store.granted()
        switches = c.store.switches()
    return Roster(admin=None if admin is None else int(admin.id), granted=granted, switches=switches,
                  devices=list(c.devices.all()))


__all__ = ["Roster", "load"]
