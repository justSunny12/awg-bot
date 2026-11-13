"""ops.py — исполнение договора модуля devices: устройства, их пиры в ядре, передача.

Порядок с ядром. Добавление: адрес, ключи, запись с причинами профиля,
блокировка адреса закрытого профиля, пир — под замком правок конфигов
интерфейсов (два добавления разом иначе получили бы один адрес); пир не встал —
запись убирается без архива: устройства не было. Удаление:
пиры, затем блокировка адреса, затем записи; пир не снялся — запись остаётся,
иначе доступ работал бы без записи, по которой его найти. Обращения к службе
хоста — вне транзакции базы: замок записи на всё время её ответа держал бы базу.

В окне переезда у устройства две записи и два пира: всё, что меняет
устройство, делается с обоими — снять один значит оставить второй работать,
переименовать одну — значит отмена переезда вернёт старое имя.

Что модулю нужно от службы хоста и соседей, которые ещё не переехали, приходит
портами (`_ports.py`, набор `Ports`); профили, блокировки и идентичность —
договорами их модулей. О снятом и переведённом устройстве людям (по просьбе
вызывающего, `notify`) модуль говорит сам — событиями после действия (`_say`).
Кто снял устройство — администратор, владелец или держатель — модуль узнаёт по
актору вызова (`who`): от этого зависит, кому и какими словами сказать.
"""
from __future__ import annotations

import logging
from typing import Callable, Final

from awgbot.agent.access.model import ROLE, DeviceId, ProfileId, Who
from awgbot.agent.blocks.model import Reasons, mask_of, reasons_of
from awgbot.agent.devices import _compose, _handover, _rekey, _say
from awgbot.agent.devices.held.model import Donor
from awgbot.agent.devices._ports import (Blocks, Gateways, Host, LimitPut, Migration, Mutations, Pool, Ports, Refused,
                                         Routing, Rows, Taken, Users)
from awgbot.agent.devices.model import (ADDRESS_BUSY, CORE, GATEWAY, NO_DEVICE, NO_SEAT, RESTART_PENDING, Device,
                                        Devices as DeviceList, Lent, Moved, Name, Owners, Parties, Party, Removed,
                                        Secret, Wire, Wires)
from awgbot.agent.devices.store import Row, Store
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import BindingRef, Claimed, Issued
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.subscription.model import Sub
from awgbot.agent.users.api import People
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Bytes, IfName, Moment, Page, WgKey

__all__ = ["Blocks", "Devices", "Gateways", "Host", "Migration", "Mutations", "Pool", "Ports", "Refused", "Routing",
           "Rows", "Taken", "Users", "call_actor"]

# строки журнала — под прежним именем: переезд кода в модуль журнал службы не меняет
log = logging.getLogger("awgbot.services")

DELETED: Final = "deleted"                               # причина архива: устройство удалено


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


class Devices:
    def __init__(self, kernel: Kernel, *, clock: Clock, identity: identity_api.Api, users: Users, blocks: Blocks,
                 ports: Ports, actor: Callable[[], str | None] = call_actor, events: Emitter | None = None,
                 people: People | None = None, who: Callable[[], Who] | None = None,
                 subscription: Callable[[ProfileId], Sub] | None = None, limit: LimitPut | None = None) -> None:
        """`identity` — коды передачи и участники; `users` — профили; `blocks` —
        причины блокировки нового и переведённого устройства; `ports` — служба хоста и соседи,
        которые ещё не переехали (их описание — у классов портов). `events` и `people` —
        куда и кому говорить; сборка без них людям не говорит. `who` — кто действует в этом
        вызове (модуль прав): по нему решается, кто снял устройство; не назван — как
        администратор. `subscription` — подписка профиля (модуль подписок): по ней держателю
        видно, работает ли подписка владельца (`donor`). `limit` — предел трафика устройства
        (операция модуля трафика): его получает устройство, заведённое для передачи."""
        self._store: Final = Store(kernel)
        self._clock: Final = clock
        self._identity: Final = identity
        self._users: Final = users
        self._blocks: Final = blocks
        self._p: Final = ports
        self._actor: Final = actor
        self._who: Final = who
        self._subscription: Final = subscription
        self._limit: Final = limit
        self._say: Final = _say.Say(events, people)

    # ── строки — в типы договора ─────────────────────────────────────────────
    @staticmethod
    def _in_slot(row: Row, slots: set[DeviceId]) -> bool:
        """В слоте шлюза — само устройство или, у двойника, его старая запись."""
        return int(row["id"]) in slots or (row["twin_of"] is not None and int(row["twin_of"]) in slots)

    def _device(self, row: Row, slots: set[DeviceId]) -> Device:
        did, twin, holder = int(row["id"]), row["twin_of"], row["holder_client_id"]
        return Device(id=did, profile=int(row["client_id"]), holder=None if holder is None else int(holder),
                      name=str(row["name"]), address=Addr4(str(row["address"])), iface=self._ifname(row),
                      keyed=bool(row["private_key"]), gateway=self._in_slot(row, slots),
                      blocked=reasons_of(int(row["block_reason"])), routing=bool(row["routing_on"]),
                      handover=self._identity.code_live("holder", did), twin_of=None if twin is None else int(twin),
                      created_at=Moment(str(row["created_at"])))

    def _ifname(self, row: Row) -> IfName:
        return self._p.host.iface(str(row["iface"] or ""))

    def _must(self, device: DeviceId) -> Row:
        row = self._store.get(device)
        if row is None:
            raise failed(NO_DEVICE)
        return row

    def _gateway(self, row: Row) -> bool:
        return self._in_slot(row, self._p.gateways.devices())

    def _pair(self, row: Row) -> list[Row]:
        """Запись и её пара переезда — в порядке «сама, вторая»; вне окна — одна."""
        other = self._store.get(int(row["twin_of"])) if row["twin_of"] is not None else \
            self._store.twin(int(row["id"]))
        return [row] if other is None else [row, other]

    def _removed(self, row: Row) -> Removed:
        holder = row["holder_client_id"]
        return Removed(device=int(row["id"]), name=str(row["name"]), profile=int(row["client_id"]),
                       holder=None if holder is None else int(holder))

    def seats(self, profile: ProfileId) -> int:
        """Занятые места профиля — по записи на устройство, как их видит человек
        (пару переезда не считать дважды); устройство в слоте шлюза — тоже место:
        им бывает только устройство профиля администратора, а он без предела."""
        return self._store.count(profile, self._p.migration.visible())

    # ── чтение ───────────────────────────────────────────────────────────────
    def get(self, device: DeviceId) -> Device:
        with self._store.snapshot():
            return self._device(self._must(device), self._p.gateways.devices())

    def list(self, profile: ProfileId, after: int = 0, limit: int = 50) -> Page[Device]:
        size = max(0, limit)
        with self._store.snapshot():
            rows = self._store.page(profile, self._p.migration.visible(), after, size + 1)
            slots = self._p.gateways.devices()
            items = tuple(self._device(r, slots) for r in rows[:size])
        return Page(items=items, next=items[-1].id if len(rows) > size and items else None)

    def held(self, holder: ProfileId) -> DeviceList:
        with self._store.snapshot():
            slots = self._p.gateways.devices()
            return [self._device(r, slots) for r in self._store.held(holder, self._p.migration.visible())]

    def count(self, profile: ProfileId) -> int:
        return self.seats(profile)

    def owners(self, device: DeviceId) -> Owners:
        row = self._store.get(device)
        if row is None:
            return Owners(owner=None, holder=None)
        holder = row["holder_client_id"]
        return Owners(owner=int(row["client_id"]), holder=None if holder is None else int(holder))

    def parties(self, device: DeviceId) -> Parties:
        with self._store.snapshot():
            row = self._must(device)
            holder = row["holder_client_id"]
            return Parties(device=int(row["id"]), owner=self._party(int(row["client_id"])),
                           holder=None if holder is None else self._party(int(holder)))

    def donor(self, device: DeviceId) -> Donor:
        row = self._store.get(device)
        if row is None:
            raise failed(NO_DEVICE)
        sub_of = self._subscription
        if sub_of is None:
            raise RuntimeError("модуля подписок в сборке нет — подписку владельца не прочитать")
        owner = self._users.get(int(row["client_id"]))
        sub = sub_of(owner.id)
        return Donor(profile=owner.id, name=owner.name, blocked=list(owner.blocked), status=sub.status, end=sub.end,
                     pause=sub.pause.mode if sub.pause is not None else None)

    def _party(self, profile: ProfileId) -> Party:
        """Сторона — профилем и привязками его участника; участника нет (приглашение не
        предъявлено, служебный профиль) или его уже не найти — без привязок."""
        prof = self._users.get(profile)
        bindings: list[BindingRef] = []
        if prof.participant is not None:
            try:
                found = self._identity.get(prof.participant).bindings
            except ApiError:
                found = []
            bindings = [BindingRef(provider=b.provider, subject=b.subject, label=b.label, handle=b.handle)
                        for b in found]
        return Party(profile=profile, name=prof.name, bindings=bindings)

    def wire(self) -> Wires:
        with self._store.snapshot():
            slots = self._p.gateways.devices()
            return [Wire(device=int(r["id"]), profile=int(r["client_id"]), name=str(r["name"]),
                         public_key=WgKey(str(r["public_key"])), address=Addr4(str(r["address"])),
                         iface=self._ifname(r), blocked=int(r["block_reason"]) != 0, gateway=self._in_slot(r, slots))
                    for r in self._store.all()]

    def secret(self, device: DeviceId) -> Secret:
        with self._store.snapshot():
            row = self._must(device)
            gateway = self._gateway(row)
        return Secret(device=int(row["id"]), private_key=WgKey(str(row["private_key"])) if row["private_key"] else None,
                      public_key=WgKey(str(row["public_key"])), preshared_key=WgKey(str(row["preshared_key"])),
                      address=Addr4(str(row["address"])), iface=self._ifname(row), profile=int(row["client_id"]),
                      gateway=gateway)

    # ── действия ─────────────────────────────────────────────────────────────
    def _free(self, extra: set[Addr4]) -> Addr4:
        """Первый свободный адрес пула: занятые — записями базы и `extra` (живой
        конфиг: пиры, которых в базе может ещё не быть; адреса, которым доверяют шлюзы)."""
        pool: Pool = self._p.pool()
        busy = self._store.addresses() | set(extra)
        for n in range(pool.start, pool.end + 1):
            candidate = f"{pool.prefix}.{n}"
            if candidate not in busy:
                return Addr4(candidate)
        raise RuntimeError("Пул IP исчерпан")

    def add(self, profile: ProfileId, name: Name, notify: bool = False, add_slot: bool = False) -> Device:
        prof = self._users.get(profile)                  # профиля нет — его отказ `no_profile`
        if add_slot and not self._by_admin():
            # число мест — условие профиля, его правит администратор: владелец себе места не добавляет
            raise ApiError("denied", {"why": ROLE})
        if self._p.migration.restart_pending():
            # до перезапуска настройки — от погашенного интерфейса: устройство
            # родилось бы на нём и не работало бы ни секунды
            raise failed(RESTART_PENDING)
        full = not prof.service and prof.device_limit != 0 and self.seats(profile) >= prof.device_limit
        if full and not add_slot:
            raise failed(NO_SEAT)
        # Закрытый профиль — закрытое устройство с первой записи: маска пишется
        # вместе со строкой, адрес закрывается до пира. Упади процесс между
        # записью, пиром и наследованием причин — устройство не осталось бы
        # открытым: такты причины профиля заново не раздают.
        born = [] if prof.service else self._blocks.owed(profile)
        with self._p.mutations.lock():
            extra = set(self._p.host.occupied()) | set(self._p.gateways.trusted())
            address = self._free(extra)
            private, public = self._p.host.keypair()
            psk = self._p.host.psk()
            try:
                device = self._p.rows.new(profile, name, public, psk, address, private, "", mask_of(born))
            except Taken as e:
                if e.refused is not None:                # следование: решения пишет второй сервер пары
                    raise e.refused from e
                raise failed(ADDRESS_BUSY, via=str(e)) from e
            if born:
                try:
                    self._p.host.block(address)
                except Refused:
                    pass                                 # причина записана — закроет сверка блокировок
            try:
                self._p.host.peer_add(public, psk, address)
            except Refused as e:
                self._p.rows.drop(device, None)          # откат: устройства не было, в историю нечего
                if born:
                    # осиротевшая блокировка закрыла бы будущего владельца адреса
                    try:
                        self._p.host.unblock(address)
                    except Refused:
                        pass
                raise failed(CORE, via=str(e)) from e
        # место под устройство — когда пир встал и до остального: не записалось — устройство убирается
        limit = _compose.seat(self, profile, device, notify) if full else int(prof.device_limit)
        if not prof.service:
            # причины профиля — на новое устройство сразу: при исчерпанном пределе,
            # приостановке или ручной блокировке оно иначе работало бы (здесь
            # доходят те, что появились у профиля после расчёта маски выше)
            self._blocks.device_inherit(device)
            if prof.routing:
                # профилю обещано «включено для всех устройств», новое — не исключение
                with self._store.tx():
                    self._store.put(device, {"routing_on": 1})
                self._p.routing.sync()
        shown = device
        if self._p.migration.running():
            # в окне переезда — парой, человеку — новый конфиг: отмена переезда
            # возвращает людей на старые пиры, и этому было бы не на что вернуться
            try:
                shown = self._p.migration.twin(device)
            except ApiError as e:                        # отказ переезда кодом — двойника доберёт он
                log.warning("add_device: двойник для %s не создан: %s", name,
                            " ".join(str(v) for v in (e.data.get("why") or e.name, e.data.get("detail")) if v))
            except Exception as e:                       # noqa: BLE001 — двойника доберёт переезд
                log.warning("add_device: двойник для %s не создан: %s", name, e)
        if prof.admin:
            # устройство администратора: SSH к хосту и записи резолвера — сразу (см. порт)
            self._p.admin_added()
        got = self.get(shown)
        if notify and not prof.service and self._by_admin():
            # предел — прочитанный до добавления (или записанный с местом под устройство): отказ чтения
            # после него обернулся бы отказом сделанного
            self._say.added(profile, {"id": int(got.id), "name": str(got.name)}, self.seats(profile), limit)
        return got

    def add_handover(self, profile: ProfileId, name: Name, traffic_limit: Bytes = Bytes(0)) -> Lent:
        return _compose.add_handover(self, profile, name, traffic_limit)

    def _by_admin(self) -> bool:
        """Действует администратор (или свой процесс, или сборка без модуля прав) — как у снятия:
        слово владельцу «администратор добавил» говорит только он."""
        if self._who is None or self._actor() is None:
            return True
        return "admin" in self._who().roles

    def remove(self, device: DeviceId, notify: bool = False) -> Removed:
        row = self._store.get(device) if notify else None
        # кто снимает и как назвать стороны — до снятия: после него записи, по которой это узнать, нет
        scene = None if row is None else self._say.scene(
            {"id": int(row["id"]), "name": str(row["name"])}, int(row["client_id"]),
            None if row["holder_client_id"] is None else int(row["holder_client_id"]), self._remover(row))
        # владельцу, у кого держатель удалил устройство, — сколько мест у него теперь: предел
        # читается до снятия (после него отказ чтения обернулся бы отказом уже сделанного)
        limit = self._users.get(scene.owner).device_limit if scene is not None and scene.by == "holder" else 0
        gone = self._remove(device)
        if scene is not None:
            self._say.removed(scene, (self.seats(scene.owner), limit) if scene.by == "holder" else None)
        return gone

    def _remover(self, row: Row) -> _say.By:
        """Кто снимает устройство: держатель этого устройства, его владелец (не администратор) или
        администратор. Своё устройство администратор снимает как администратор — так его и
        называли прежде. Вызов без актора (свой процесс) и сборка без модуля прав — как
        администратор: о таком снятии держателю и говорили «удалено администратором»."""
        if self._who is None or self._actor() is None:
            return "admin"
        who = self._who()
        holder = row["holder_client_id"]
        if who.holder is not None and holder is not None and int(holder) == who.holder:
            return "holder"
        if who.profile is not None and who.profile == int(row["client_id"]) and "admin" not in who.roles:
            return "owner"
        return "admin"

    def _remove(self, device: DeviceId, archive: str | None = DELETED) -> Removed:
        """`archive` — причина архива записи; `None` — без архива: откат только что заведённого."""
        row = self._must(device)
        if self._gateway(row):
            raise failed(GATEWAY)
        pair = self._pair(row)
        for peer in pair:
            try:
                self._p.host.peer_remove(WgKey(str(peer["public_key"])), self._ifname(peer))
            except Refused as e:
                raise failed(CORE, via=str(e)) from e
        # блокировку — ПОСЛЕ снятия пира (не снялся — устройство в конфиге и
        # должно остаться закрытым) и обязательно: осиротевшая закрыла бы
        # будущего владельца адреса — адреса выдаются повторно
        if int(row["block_reason"]) != 0:
            for peer in pair:
                try:
                    self._p.host.unblock(Addr4(str(peer["address"])))
                except Refused:
                    pass
        for peer in pair:
            if int(peer["id"]) != device:
                self._p.rows.drop(int(peer["id"]), None)
        self._p.rows.drop(device, archive)
        return self._removed(row)

    def rename(self, device: DeviceId, name: Name) -> Device:
        row = self._must(device)
        with self._store.tx():
            for peer in self._pair(row):
                self._store.put(int(peer["id"]), {"name": name})
        return self.get(device)

    def rekey(self, device: DeviceId) -> Device:
        return _rekey.rekey(self, device)

    def move(self, device: DeviceId, profile: ProfileId, add_slot: bool = False, notify: bool = False) -> Moved:
        row = self._store.get(device) if notify else None
        moved = _rekey.move(self, device, profile, add_slot)
        if row is not None:
            self._say.moved({"id": int(device), "name": str(row["name"])}, moved, moved.holder)
        return moved

    def handover(self, device: DeviceId) -> Issued:
        return _handover.handover(self, device)

    def handover_regenerate(self, device: DeviceId) -> Issued:
        return _handover.regenerate(self, device)

    # ── для модулей агента ───────────────────────────────────────────────────
    def mask_put(self, device: DeviceId, add: Reasons, drop: Reasons) -> Reasons:
        after = self._store.mask(device, mask_of(add), ~mask_of(drop))
        return [] if after is None else reasons_of(after)

    def lost(self, device: DeviceId) -> Removed:
        row = self._must(device)
        self._p.rows.drop(device, DELETED)
        return self._removed(row)

    def quarantine(self, public_key: WgKey, preshared_key: WgKey, address: Addr4, iface: IfName) -> DeviceId | None:
        name = self._p.unknown(address)
        try:
            return self._p.rows.new(self._users.service(), name, public_key, preshared_key, address, None, iface)
        except Taken as e:
            if e.refused is not None:
                log.info("reconcile_peers: следование — пир %s (%s) не заводится", name, address)
                return None
            # адрес ещё за уходящей записью (порог пропаж не выбран): пропускаем
            # этот пир, а не всю сверку — он попадёт сюда, когда она уйдёт
            log.warning("reconcile_peers: пир %s (%s) пока не в карантине: %s", name, address, e)
            return None

    def claimed(self, claimed: Claimed) -> None:
        _handover.claimed(self, claimed)

    # ── для сборки агента: не операции договора ──────────────────────────────
    def pair(self, device: DeviceId) -> DeviceList:
        """Устройство и его двойник переезда — [само, второе]; нет его — пусто."""
        with self._store.snapshot():
            row = self._store.get(device)
            if row is None:
                return []
            slots = self._p.gateways.devices()
            return [self._device(r, slots) for r in self._pair(row)]

    def claim_after(self, claimed: Claimed) -> Callable[[], None] | None:
        """Что свести после коммита предъявления кода передачи (`None` — нечего)."""
        return _handover.after(self, claimed)

    def resync(self) -> None:
        """Сверить наборы доступа через шлюзы с флагами устройств — после записи, которая меняет,
        в чьём наборе адрес устройства (держатель стал владельцем, устройство ушло держателю)."""
        self._p.routing.sync()

    def rehome(self, device: DeviceId, profile: ProfileId) -> None:
        """Устройство (и его пара) — владельцу `profile`, без держателя: держатель
        стал владельцем. Пиры в ядре те же."""
        with self._store.tx():
            row = self._store.get(device)
            if row is None:
                return
            for peer in self._pair(row):
                self._store.put(int(peer["id"]), {"client_id": profile, "holder_client_id": None})
