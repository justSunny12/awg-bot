"""api.py — договор модуля blocks.

Что на цели должно быть и что из этого следует, решает этот модуль: причина профиля ложится на
все его устройства, доступ адреса в ядре закрывается с первой причиной и открывается со снятием
последней; в окне переезда — на обеих записях пары. Запись причин — в транзакции; ядро
приводится к записанному после её коммита (`Kernel.after_commit`), отказ службы хоста — не отказ
операции: расхождение возвращает такт `blocks.sync`.

Нижним модулям модуль отвечает исполнением их портов (`blocks/serves.py`): `devices.Lifecycle`
(`device_born`, `device_moved`, `device_leaving`) и `users.Dependents` (`profile_leaving`); правила
исполнения:
- `device_born` — причины, которые профиль раздаёт устройствам (ручные причины профиля,
  `traffic_profile`, `expiry`, `paused`), ложатся в той же транзакции; адрес закрывается после её
  коммита — до пира; служебный профиль причин не раздаёт;
- `device_moved` — `moved`: причины нового ставятся (как новому устройству), полученные от
  прежнего снимаются — следствия подписки и предела всегда, ручная причина профиля — если она есть
  у профиля `donor`; собственные причины устройства остаются; сначала ставятся, потом снимаются.
  `rehomed` (держатель стал владельцем) — по новому владельцу ставятся и снимаются только `expiry`
  и `paused`. Новый владелец — служебный профиль — без изменений;
- `device_leaving` — причины записи в историю (`device_block_histories`) и прочь; адрес
  открывается после коммита (осиротевшая блокировка закрыла бы будущего владельца адреса);
- `profile_leaving` — открытый эпизод блокировки профиля в историю, причины прочь.
Роли без пары серверов — `blocks/serves.py::NotFollowing` (порт `Following` всегда «не следует»).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, DeviceId, DeviceSet, ProfileId, internal, rule
from awgbot.agent.blocks.model import (Blocked, Closure, DeviceClosure, ManualDevice, ManualDevices, ManualProfile,
                                       ManualProfiles, ProfileClosure, Reason)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4


class Following(Protocol):
    """Что решает второй сервер пары — порт к резерву (исполнение — `reserve/serves.py` над
    блокировками держателя данных)."""

    def blocks(self) -> list[Addr4] | None:
        """Адреса, закрытые у держателя данных; `None` — сервер не следует, брать из базы."""


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    @rule(HANDS, owning="device", arg="device")
    def device(self, device: DeviceId) -> Closure:
        """Причины на устройстве; нет его — `failed{no_device}`. Мгновенная."""

    @read
    @rule(USERS, owning="profile", arg="profile")
    def devices(self, profile: ProfileId) -> list[DeviceClosure]:
        """Причины на устройствах владельца — только у закрытых, по записи на устройство."""

    @read
    @rule(USERS, owning="profile", arg="holder")
    def held(self, holder: ProfileId) -> list[DeviceClosure]:
        """Причины на устройствах, переданных профилю, — только у закрытых."""

    @read
    @rule(HANDS, owning="donor", arg="profile")
    def profile(self, profile: ProfileId) -> Closure:
        """Причины на профиле; нет его — `failed{no_profile}`. Держателю открыт и профиль
        владельца переданного ему устройства: почему закрыт доступ на переданном (все причины
        профиля владельца)."""

    @read
    @rule(ADMINS)
    def profiles(self) -> list[ProfileClosure]:
        """Закрытые профили — перечню администратора."""

    @read
    @internal
    def closed(self) -> list[Addr4]:
        """Адреса записей устройств, у которых есть хоть одна причина (обе записи пары; устройства
        в слотах шлюзов — нет), по возрастанию: отчёту восстановления копии (`backups` — какие
        адреса закрыть до подъёма интерфейсов). Мгновенная; ядро не читает."""

    # ── вручную ──────────────────────────────────────────────────────────────
    @act
    @rule(HANDS, owning="device", arg="device", via=CHAT, target="device")
    def device_block(self, device: DeviceId, reason: ManualDevice) -> Blocked:
        """Закрыть устройство вручную. `failed{no_device}`; в слоте — `failed{gateway}`; не
        администратор и причина не `user` — `denied{reason}`. Событие второй стороне (владельцу,
        держателю; не действующему): `evt_profile_blocked.device_by_admin | device_by_owner |
        device_by_holder`; причина `admin_silent` — молча. «Администратором» говорится, только
        когда у действия есть актор: вызов без актора (свой процесс) действует как администратор —
        обеим сторонам `device_by_admin` с `by_admin = false`. Своё устройство администратор
        закрывает как владелец."""

    @act
    @rule(HANDS, owning="device", arg="device", via=CHAT, target="device")
    def device_unblock(self, device: DeviceId, reasons: ManualDevices) -> Blocked:
        """Снять ручные причины с устройства одной записью («Снять все» — одним вызовом). Говорят
        (`evt_profile_unblocked.device | device_by_holder`) второй стороне, только если причин не
        осталось вовсе и среди снятых была видимая; вызов без актора — обеим сторонам `device`."""

    @act
    @internal
    def profile_block(self, profile: ProfileId, reason: ManualProfile) -> Blocked:
        """Закрыть профиль вручную: причина — на профиль и все его устройства. Профиль
        администратора и служебный — `failed{admin_profile}`. `admin_notified` — владельцу
        `evt_profile_blocked.profile_by_admin`, держателям его устройств — `device_by_admin` с
        `by_admin = true` (профиль закрывает только администратор — и у вызова без актора);
        `admin_silent` — молча. Публичный вход — `people.block`."""

    @act
    @internal
    def profile_unblock(self, profile: ProfileId, reasons: ManualProfiles) -> Blocked:
        """Снять с профиля и его устройств названные ручные причины, которые на профиле стоят
        (скрытая первой); ни одной не стоит — ничего не меняется. О снятии скрытой причины не
        говорят; о видимой — владельцу (`evt_profile_unblocked.profile`), если на профиле не
        осталось ни одной причины (приостановка — тоже причина), и держателю (`device`), если их не
        осталось на его устройстве. Записи — в транзакции вызывающего, адреса в ядре открываются
        после её коммита. Публичный вход — `people.unblock`."""

    # ── следствия подписки и трафика ─────────────────────────────────────────
    @act
    @internal
    def device_put(self, device: DeviceId, reason: Reason, on: bool) -> bool:
        """Поставить или снять причину на устройстве и его паре. Устройство в слоте причин не
        получает. `False` — ничего не изменилось."""

    @act
    @internal
    def profile_put(self, profile: ProfileId, reason: Reason, on: bool) -> bool:
        """Поставить или снять причину на профиле — только на нём: по устройствам её разносит
        вызывающий. Снята последняя — эпизод блокировки уходит в историю; причина `paused`
        эпизода не открывает и не закрывает (у приостановки своя история). `False` — без изменений."""

    # ── сверки ───────────────────────────────────────────────────────────────
    @act
    @internal
    def sync(self, prune: bool = False) -> int:
        """Сверить ядро с причинами: закрыт каждый адрес, у записи которого есть причина; с
        `prune` — открыт адрес записи без причин. Адреса, которых в базе нет, и устройства в
        слотах не трогаются. Под следованием за вторым сервером пары (`Following`) — только список
        держателя данных: свои причины поверх него не накладываются (`prune` снимает и их). Ядро не
        прочитано (отказ `fw.drop_live`) — только наложить, ничего не снимая. Хост перезагружался с прошлой
        сверки (`health.boot().id` не тот, что в отметке `blocks_boot`) — список ставится заново
        целиком. Ответ — число исправлений. Зовут: такт `blocks.sync`; журнал резерва — после
        применения событий следования (вызов вниз, вместо `wake`). Ходит к службе хоста."""

    @act
    @internal
    def merge(self, devices: DeviceSet) -> None:
        """После слияния копий (`backups.merge_return`, восстановление): причины, которые профиль
        раздаёт устройствам, на записях `devices` — по их нынешним владельцам (как `device_born`;
        собственные причины устройства остаются), затем доступ адресов в ядре — после коммита.
        Причины по трафику и срокам сверяют `traffic.recheck`, `subscription.recheck`. Без слов."""


_ALL: Final = frozenset({"device", "devices", "held", "profile", "profiles", "closed", "device_block", "device_unblock",
                         "profile_block", "profile_unblock", "device_put", "profile_put", "sync", "merge"})
SERVED: Final = {"server": _ALL, "gateway": frozenset(), "guest": _ALL}

__all__ = ["Api", "Following", "SERVED"]
