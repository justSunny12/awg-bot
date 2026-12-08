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
  открывается после коммита (осиротевшая блокировка закрыла бы будущего владельца адреса). Уходит
  половина пары переезда — строки истории нет: устройство живёт второй записью с теми же причинами;
- `profile_leaving` — открытый эпизод блокировки профиля в историю, причины прочь.

Порт модуля (`needs.py`) — `Pauses`: вид идущей приостановки профиля (исполняет `subscription`) —
показу причин.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, DeviceId, ProfileId, internal, rule
from awgbot.agent.blocks.model import (Blocked, Closure, DeviceClosure, ManualDevice, ManualDevices, ManualProfile,
                                       ManualProfiles, ProfileClosure, Reason)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    @rule(HANDS, owning="device", arg="device")
    def device(self, device: DeviceId) -> Closure:
        """Причины на устройстве; нет его — `failed{no_device}`. Мгновенная. `reasons` — видимые тому,
        кто спрашивает, `shown` — видимые владельцу и держателю (`Closure`)."""

    @read
    @rule(USERS, owning="profile", arg="profile")
    def devices(self, profile: ProfileId) -> list[DeviceClosure]:
        """Причины на устройствах владельца — по записи на закрытое устройство. Не-администратору — только
        устройства, закрытые видимыми ему причинами (`reasons` — как у `device`): запись с одними скрытыми
        выдала бы скрытую причину."""

    @read
    @rule(HANDS, owning="donor", arg="profile")
    def profile(self, profile: ProfileId) -> Closure:
        """Причины на профиле; нет его — `failed{no_profile}`. Держателю открыт и профиль
        владельца переданного ему устройства: почему закрыт доступ на переданном (причины
        профиля владельца, видимые ему)."""

    @read
    @rule(ADMINS)
    def profiles(self) -> list[ProfileClosure]:
        """Закрытые профили — перечню администратора."""

    @read
    @internal
    def profile_reasons(self, profile: ProfileId) -> list[Reason]:
        """Все причины на профиле, кто бы ни действовал, — модулям агента, которым нужно решение по
        причинам, а не показ (стоит ли `paused`, открыт ли доступ). Нет профиля — `failed{no_profile}`.
        Мгновенная."""

    @read
    @internal
    def device_reasons(self, device: DeviceId) -> list[Reason]:
        """Все причины на устройстве, кто бы ни действовал (как `profile_reasons`). Нет его —
        `failed{no_device}`. Мгновенная."""

    @read
    @internal
    def profiles_with(self, reason: Reason) -> list[ProfileId]:
        """Профили, на которых стоит причина `reason`, — одним чтением масок, без показа: `shown` спрашивает вид
        приостановки по профилю, а списку подписок нужна только сама причина. Мгновенная."""

    @read
    @internal
    def pause_shown(self, profile: ProfileId) -> bool:
        """Видна ли владельцу и держателю причина `paused` профиля — по правилу `Closure.shown`, кто бы ни
        спрашивал: подпискам, которые по тому же правилу прячут вид приостановки администратора. Причины
        `paused` нет — `False`. Нет профиля — `failed{no_profile}`. Мгновенная."""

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
        """Закрыть устройство вручную; `Blocked.reasons` — причины после, видимые действующему.
        `failed{no_device}`; в слоте — `failed{gateway}`; не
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
        слотах не трогаются. Сверяется принятый службой хоста список: расхождение ядра с принятым (и после
        перезагрузки хоста) служба хоста чинит сама; принятый не прочитан — ничего не трогается. Ответ —
        число исправлений. Зовёт такт `blocks.sync`. Ходит к службе хоста."""


_ALL: Final = frozenset({"device", "devices", "profile", "profiles", "profile_reasons", "device_reasons",
                         "profiles_with", "pause_shown", "closed", "device_block", "device_unblock", "profile_block",
                         "profile_unblock", "device_put", "profile_put", "sync"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}

__all__ = ["Api", "SERVED"]
