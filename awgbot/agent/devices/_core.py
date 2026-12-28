"""_core.py — общее частей модуля devices: что модуль получил от сборки, строка базы в типах договора,
пара переезда, интерфейсы, кто действует.

Порты верхних (`Peering`, `Lifecycle`, `Relocation`, `Reserved`, `Blocking`) берутся при обращении: сборка ставит
их после того, как собраны верхние модули. Замок записи с пиром (выдача адреса, счёт мест, перевод,
перевыпуск ключей) — свой у модуля и повторно входимый: заведение устройства в окне переезда рождает
двойника тем же потоком.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import DeviceId, ProfileId, Who
from awgbot.agent.devices._say import Say
from awgbot.agent.devices.needs import Blocking, Lifecycle, Peering, Relocation, Reserved
from awgbot.agent.devices.model import NO_DEVICE, Device, Lane, Relocating, Seat
from awgbot.agent.devices.store import Row, Store
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.users import api as users_api
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, Moment


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


@dataclass(frozen=True)
class View:
    """Что нужно, чтобы назвать записи одного ответа: интерфейсы, окно переезда, служебный профиль."""
    lanes: tuple[Lane, ...]
    relocating: Relocating
    service: ProfileId


class Pairs:
    """Пары переезда среди строк, прочитанных заранее: вторая запись пары ищется в них, а не запросом на
    каждую строку (чтения всего списка зовут каждый такт опроса трафика и сверки, страницы — экраны).
    Строки — вся таблица или строки ответа вместе с их вторыми записями (`Core.pairs`)."""

    def __init__(self, rows: list[Row]) -> None:
        self._by_id = {int(r["id"]): r for r in rows}
        self._by_first = {int(r["twin_of"]): r for r in rows if r["twin_of"] is not None}

    def pair(self, row: Row) -> list[Row]:
        """Как `Core.pair`, но по строкам чтения; вторая запись, которой среди них нет, — «пары нет»."""
        other = self._by_id.get(int(row["twin_of"])) if row["twin_of"] is not None else \
            self._by_first.get(int(row["id"]))
        return [row] if other is None else [row, other]


@dataclass(frozen=True)
class Core:
    store: Store
    clock: Clock
    conf: Conf
    users: users_api.Api
    identity: identity_api.Api
    access: access_api.Api
    say: Say
    actor: Callable[[], str | None]
    peering: Bind[Peering]
    lifecycle: Bind[tuple[Lifecycle, ...]]
    relocation: Bind[Relocation]
    reserved: Bind[Reserved]
    blocking: Bind[Blocking]
    lock: threading.RLock = field(default_factory=threading.RLock)

    # ── взгляд ───────────────────────────────────────────────────────────────
    def view(self) -> View:
        return View(lanes=tuple(self.peering.get().lanes()), relocating=self.relocation.get().state(),
                    service=self.users.service())

    @staticmethod
    def iface(raw: object, lanes: tuple[Lane, ...]) -> IfName:
        """Имя интерфейса записи: пустое в базе — основной (первый из интерфейсов устройств); явное имя носит
        только запись не на основном — в окне переезда или на прежнем основном до его гашения."""
        name = str(raw or "")
        if name:
            return IfName(name)
        return lanes[0].name if lanes else IfName(name)

    def must(self, device: int) -> Row:
        row = self.store.get(device)
        if row is None:
            raise failed(NO_DEVICE)
        return row

    def pair(self, row: Row) -> list[Row]:
        """Запись и её пара переезда — в порядке «сама, вторая»; вне окна (или висячая ссылка) — одна."""
        other = self.store.get(int(row["twin_of"])) if row["twin_of"] is not None else \
            self.store.twin(int(row["id"]))
        return [row] if other is None else [row, other]

    def pairs(self, rows: list[Row]) -> Pairs:
        """Пары переезда строк одного ответа: вторые записи — одним запросом на ответ, а не на строку."""
        return Pairs(rows + self.store.partners(rows))

    def handovers(self) -> frozenset[int]:
        """Записи с живым кодом передачи — одним чтением, для ответа из многих записей."""
        return frozenset(self.identity.codes_live("holder"))

    def device(self, row: Row, view: View, pairs: Pairs | None = None,
               handovers: frozenset[int] | None = None) -> Device:
        """`handovers` — записи с живым кодом передачи, уже прочитанные вызывающим (`Core.handovers`);
        не передан — код этой записи читается отдельно."""
        did, holder = int(row["id"]), row["holder_client_id"]
        pair = self.pair(row) if pairs is None else pairs.pair(row)
        other = pair[1] if len(pair) > 1 else None
        twin_of = int(row["twin_of"]) if other is not None and row["twin_of"] is not None else None
        if other is None:
            visible = True
        else:
            # идёт переезд — видна новая запись пары (двойник); нет — первая
            visible = (twin_of is not None) == view.relocating.show_new
        profile = int(row["client_id"])
        keyed = bool(row["private_key"])
        return Device(id=did, profile=profile, holder=None if holder is None else int(holder), name=str(row["name"]),
                      address=Addr4(str(row["address"])), iface=self.iface(row["iface"], view.lanes), keyed=keyed,
                      gateway=bool(row["is_gateway"]), foreign=profile == view.service and not keyed,
                      handover=self.identity.code_live("holder", did) if handovers is None else did in handovers,
                      pair=None if other is None else int(other["id"]), twin_of=twin_of, visible=visible,
                      created_at=Moment(str(row["created_at"])))

    def get(self, device: int) -> Device:
        with self.store.snapshot():
            return self.device(self.must(device), self.view())

    def seat(self, profile: ProfileId, limit: int, show_new: bool) -> Seat:
        used = self.store.count(profile, show_new)
        return Seat(profile=profile, used=used, limit=limit, free=limit == 0 or used < limit)

    def seats(self, profile: ProfileId) -> Seat:
        """Места профиля: по записи на устройство, как их видит человек (пару переезда не считать
        дважды); устройство в слоте шлюза — тоже место. Служебному — предела нет."""
        prof = self.users.get(profile)                   # профиля нет — его отказ `no_profile`
        limit = 0 if prof.service else int(prof.device_limit)
        return self.seat(profile, limit, self.relocation.get().state().show_new)

    # ── кто действует ────────────────────────────────────────────────────────
    def who(self) -> Who | None:
        """Кто действует в этом вызове; вызов без актора (свой процесс) — `None`."""
        if self.actor() is None:
            return None
        return self.access.whoami()

    def by_admin(self) -> bool:
        """Действует администратор — или свой процесс: слово «администратор добавил» говорит только он."""
        who = self.who()
        return who is None or "admin" in who.roles

    # ── соседи по записи ─────────────────────────────────────────────────────
    def born(self, device: DeviceId, profile: ProfileId) -> None:
        for one in self.lifecycle.get():
            one.device_born(device, profile)

    def leaving(self, device: DeviceId, *, archive: bool) -> None:
        for one in self.lifecycle.get():
            one.device_leaving(device, archive)

    def slot_left(self, device: DeviceId) -> None:
        for one in self.lifecycle.get():
            one.slot_left(device)


__all__ = ["Core", "Pairs", "View", "failed"]
