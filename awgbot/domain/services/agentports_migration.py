"""
agentports_migration.py — порты модуля переезда профилей агента над прежним слоем.

Каждая операция зовёт прежний метод `services` или фасад службы хоста по имени в
момент вызова: тесты подменяют методы на экземпляре (`_retire_interface`,
`_prune_old_kernel_builds`, `_promote_migration_interface`, `migration_available`,
`migration_running`, `migration_blocked_reason`, `private_dns_on_migration_start`,
`db.update_device_fields`, `db.delete_device`, …) и функции фасадов (`awg.*`,
`awglock.*`, `settings.*`, `coreclient.iface`), и подмена доходит до модуля. Форма
вызова прежнего метода — та же, что была в прежнем теле. Где прежний код спрашивал
`hasattr(self, …)` о соседе, порт молчит (или отвечает `None`), если соседа нет.

Отказ фасада, который тело ловит, порт отдаёт исключением модуля с теми же словами;
отказ, который уходил вызывающему, — как есть. Конфиги интерфейсов на диске
(имена, текст ради занятых подсетей, удаление конфига при откате подготовки) —
здесь, как читались прежде: операций службы хоста для них ещё нет.

Гостевой экземпляр модуль собирает так же: его прежние методы отвечали по его же базе.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.agent.migration.ops import HostError, IfaceFailed, Ports, ScriptFailed
from awgbot.common import config
from awgbot.domain.services import agentports_reserve


class _Devices:
    def __init__(self, services) -> None:
        self._s = services

    def service_client_id(self):
        return self._s.db.get_service_client_id()

    def all(self):
        return self._s.db.list_all_devices()

    def of_profile(self, profile):
        return self._s.db.list_devices(profile)

    def device(self, device):
        return self._s.db.get_device(device)

    def client(self, profile):
        return self._s.db.get_client(profile)

    def cohort_ids(self):
        return self._s.db.cohort_ids()

    def cohort_set(self, ids) -> None:
        self._s.db.cohort_set(ids)

    def cohort_clear(self) -> None:
        self._s.db.cohort_clear()

    def twins_by_origin(self):
        return self._s.db.twins_by_origin()

    def twin_duplicates(self):
        return self._s.db.twin_duplicates()

    def ensure_twin_unique(self) -> None:
        self._s.db.ensure_twin_unique()

    def pending_twins(self):
        return self._s.db.pending_twins()

    def claim_first_handshake(self, device, ts):
        return self._s.db.claim_first_handshake(device, ts)

    def allocate_ip(self, *, subnet_prefix, occupied_extra, start_host, end_host):
        return self._s.db.allocate_ip(subnet_prefix=subnet_prefix, occupied_extra=occupied_extra,
                                      start_host=start_host, end_host=end_host)

    def create_twin(self, profile, name, public_key, psk, address, *, private_key, traffic_limit, iface, twin_of,
                    block_reason):
        # отказ уникальности переводит прежний пакет переезда: переходнику класс ошибки базы не положен
        from awgbot.domain.migration.start import create_twin
        return create_twin(self._s.db, profile, name, public_key, psk, address, private_key=private_key,
                           traffic_limit=traffic_limit, iface=iface, twin_of=twin_of, block_reason=block_reason)

    def update(self, device, **fields) -> None:
        self._s.db.update_device_fields(device, **fields)

    def delete(self, device, archive_reason) -> None:
        self._s.db.delete_device(device, archive_reason=archive_reason)

    def set_holder(self, device, holder) -> None:
        self._s.db.set_device_holder(device, holder)

    def move_friend(self, source, target) -> None:
        self._s.db.move_device_friend(source, target)

    def merge_traffic(self, source, target) -> None:
        self._s.db.merge_traffic(source, target)

    def transaction(self):
        return self._s.db.transaction()


class _Peers:
    def mutation_lock(self):
        from awgbot.infra import awg
        return awg.mutation_lock

    def iface_of(self, raw):
        from awgbot.infra import awg
        return awg.iface_of(raw)

    def occupied(self, iface):
        from awgbot.infra import awg
        return awg.read_occupied_ips(iface)

    def keypair(self):
        from awgbot.infra import awg
        return awg.gen_keypair()

    def psk(self, iface):
        from awgbot.infra import awg
        return awg.read_server_params(iface=iface)["psk"]

    def server_params(self, iface):
        from awgbot.infra import awg
        try:
            return awg.read_server_params(iface=iface)
        except awg.AwgError as e:
            raise HostError(str(e)) from e

    def add(self, public_key, psk, address, iface) -> None:
        from awgbot.infra import awg
        awg.add_peer(public_key, psk, address, iface=iface)

    def remove(self, public_key, iface) -> None:
        from awgbot.infra import awg
        try:
            awg.remove_peer(public_key, iface=iface)
        except awg.AwgError as e:
            raise HostError(str(e)) from e

    def dump(self, iface):
        from awgbot.infra import awg
        try:
            return awg.show_dump(iface)
        except awg.AwgError as e:
            raise HostError(str(e)) from e


class _Gate:
    def close(self, address) -> None:
        from awgbot.infra import awg
        try:
            awg.block_ip(address)
        except awg.AwgError as e:
            raise HostError(str(e)) from e

    def open(self, address) -> None:
        from awgbot.infra import awg
        try:
            awg.unblock_ip(address)
        except awg.AwgError as e:
            raise HostError(str(e)) from e


class _Resolver:
    def __init__(self, services) -> None:
        self._s = services

    def on_start(self, prefix):
        return self._s.private_dns_on_migration_start(prefix)

    def on_cancel(self):
        return self._s.private_dns_on_cancel()

    def on_promote(self, prefix):
        return self._s.private_dns_on_promote(prefix)


class _SshAccess:
    def __init__(self, services) -> None:
        self._s = services

    def reconcile(self):
        return self._s.reconcile_ssh_access()


class _Slots:
    def __init__(self, services) -> None:
        self._s = services

    def by_device(self, device):
        return self._s.db.gateway_by_device(device)

    def move(self, slot, device) -> None:
        self._s.db.gateway_update(slot, device_id=device)

    def device_moved(self, slot, old_public_key, new_public_key) -> None:
        if hasattr(self._s, "gwkeep_device_moved"):
            self._s.gwkeep_device_moved(slot, old_public_key, new_public_key)


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services
        self._r = agentports_reserve.of(services)

    def refuse_if_away(self) -> None:
        _verdict, e = self._r.away_refused()
        if e is not None:
            raise e

    def away(self):
        return bool(self._s.reserve_away()) if hasattr(self._s, "reserve_away") else False

    def peer(self) -> str:
        # то же имя, что подставляет в слова отказ резерва
        return str(self._s.reserve_peer_name() or "") if hasattr(self._s, "reserve_peer_name") else ""

    def refusal(self, error):
        return agentports_reserve.refusal_error(self._r.refusal(str(error)))


class _Generation:
    def target(self):
        from awgbot.infra import awglock
        return awglock.target_generation()

    def applied(self):
        from awgbot.infra import awglock
        return awglock.applied_generation()

    def protocol_id(self):
        from awgbot.infra import awglock
        return awglock.protocol_id()

    def write_state(self, **fields) -> None:
        from awgbot.infra import awglock
        awglock.write_state(**fields)


class Host:
    """Служба хоста и конфиги интерфейсов на диске. Без экземпляра прежнего слоя:
    снятие интерфейса и уборку сборок прежний слой зовёт и с класса."""

    def define(self, iface, prefix, port):
        from awgbot.infra import ifacelife
        try:
            return ifacelife.define(iface, prefix, port)
        except ifacelife.ScriptFailed as e:
            raise ScriptFailed(str(e)) from e
        except ifacelife.IfaceLifeError as e:
            raise IfaceFailed(str(e)) from e

    def retire(self, iface) -> None:
        from awgbot.infra import ifacelife
        try:
            ifacelife.retire(iface)
        except ifacelife.IfaceLifeError as e:
            raise HostError(str(e)) from e

    def awg_prune(self):
        from awgbot.infra import hostfacts
        return hostfacts.awg_prune()

    def conf_names(self, conf_dir):
        if not Path(conf_dir).is_dir():
            return None
        return {p.stem for p in Path(conf_dir).glob("*.conf")}

    def conf_texts(self, conf_dir):
        used = ""
        try:
            for conf in Path(conf_dir).glob("*.conf"):
                used += conf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
        return used

    def conf_unlink(self, conf_dir, iface) -> None:
        Path(conf_dir, f"{iface}.conf").unlink()


class _Setup:
    def migration_interface(self):
        return config.MIGRATION_INTERFACE

    def migration_subnet_prefix(self):
        return config.MIGRATION_SUBNET_PREFIX

    def awg_dir(self):
        return config.AWG_DIR

    def awg_interface(self):
        return config.AWG_INTERFACE

    def subnet_prefix(self):
        return config.SUBNET_PREFIX

    def server_port(self):
        return config.SERVER_PORT

    def ip_host_start(self):
        return config.IP_HOST_START

    def ip_host_end(self):
        return config.IP_HOST_END

    def set_value(self, key, value):
        from awgbot.common import settings
        return settings.set_value(key, value)

    def get_int(self, key, default):
        from awgbot.common import settings
        return settings.get_int(key, default)

    def guest(self):
        return bool(config.GUEST)


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def available(self):
        return self._s.migration_available()

    def running(self):
        return self._s.migration_running()

    def blocked_reason(self):
        return self._s.migration_blocked_reason()

    def retire_interface(self, iface) -> None:
        self._s._retire_interface(iface)

    def prune_old_kernel_builds(self) -> None:
        self._s._prune_old_kernel_builds()

    def promote(self):
        return self._s._promote_migration_interface()


def _participant(services):
    """Участник профиля — модулем профилей (адресат поздравления с переездом)."""
    def of(profile):
        from awgbot.domain.services import eventto      # пакет services сам собирается из этих портов
        return eventto.participant(services, profile)
    return of


def ports(services) -> Ports:
    return Ports(devices=_Devices(services), peers=_Peers(), gate=_Gate(), resolver=_Resolver(services),
                 sshaccess=_SshAccess(services), slots=_Slots(services), reserve=_Reserve(services),
                 generation=_Generation(), host=Host(), setup=_Setup(), hooks=_Hooks(services),
                 participant=_participant(services))
