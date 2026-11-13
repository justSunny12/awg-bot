"""
agentports_routing.py — порты модуля маршрутизации агента над прежним слоем.

Каждая операция зовёт прежний метод `services` по имени в момент вызова: тесты
и сборки подменяют методы на экземпляре (`_probe_slot`, `_rt_window_size`,
`reconcile_routing`, `routing_engaged`, `rt_slots`, `routing_link_ok`, `SWITCH_WAIT_S`,
`guest_rf_spare`, `db.gateways`, …), и подмена доходит до
модуля. Шаги, которые прежний слой подменяет у самой маршрутизации, модуль зовёт
через порты `Hooks` и `ActiveHooks` (состав слотов, ожидание замка переключения,
«линк в порядке»). Хост — объекты прежних фасадов (`infra.routing`, `common.settings`):
функции фасада модуль берёт по имени в момент вызова. Где прежний код спрашивал
`hasattr(self, …)` о соседе, порт отвечает `None`, если соседа нет.

Память процесса (окно замеров, память зондов, кэш списков) — одна на экземпляр
прежнего слоя: модуль агента может собраться на нём не один раз (ленивая
сборка из двух потоков), а окно замеров обязано быть одним. Окно лежит в
`_rt_windows` экземпляра, как лежало прежде, — его читает съёмка стенда.

Гостевой экземпляр модуль собирает так же: его прежние методы отвечали по его же базе.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.routing.live import Live
from awgbot.agent.routing.ops import Conf, Ports, ProvisionFailed
from awgbot.common import config
from awgbot.domain.services import agentports_reserve


class _Host:
    def listen_addrs(self) -> list[str]:
        from awgbot.infra import resolver
        return resolver.listen_addrs()

    def boot_id(self) -> str:
        from awgbot.infra import bootid
        return bootid.read_boot_id()

    def provision(self) -> str:
        from awgbot.infra import routeprov
        try:
            return routeprov.provision()
        except routeprov.ProvisionError as e:
            raise ProvisionFailed(str(e)) from None

    def monotonic(self) -> float:
        # часы досева — у прежнего пакета: тесты подменяют `time` его модуля
        from awgbot.domain.services.routing import access
        return access.monotonic()

    def jitter(self, base: float) -> float:
        from awgbot.util import backoff
        return backoff.jitter(base)

    def evidence(self, threshold: int) -> Any:
        from awgbot.domain.evidence import EvidenceProbe
        return EvidenceProbe(threshold)


class _Slots:
    def __init__(self, services) -> None:
        self._s = services

    def preferred(self):
        return self._s.preferred_gateway()

    def gateways(self) -> list:
        return self._s.db.gateways()

    def slot(self, slot):
        return self._s._gw_slot(slot)

    def ensure_policy(self) -> None:
        self._s._ensure_gateway_policy()

    def ping_forget(self, slot: int) -> None:
        self._s._gw_ping_forget(slot)

    def lan_map_tick(self, slot_policy: bool | None = None) -> None:
        # без аргумента, когда тело его не назвало: так звал прежний такт
        if slot_policy is None:
            self._s.lan_map_tick()
        else:
            self._s.lan_map_tick(slot_policy=slot_policy)

    def link(self, gw) -> str:
        return self._s._gw_link(gw)

    def display(self, gw) -> str:
        return self._s._gw_display(gw)

    def display_h(self, gw) -> str:
        return self._s._gw_display_h(gw)

    def card_link(self, gw) -> str:
        return self._s._gw_card_link(gw)

    def virtual(self, gw):
        return self._s._gw_virtual(gw) if hasattr(self._s, "_gw_virtual") else None

    def minus(self, slot: int, rx: int, tx: int) -> tuple[int, int]:
        return self._s.channel.minus(slot, rx, tx)

    def replacing(self, slot) -> bool:
        replacing = getattr(self._s, "gwjoin_replacing", None)
        return bool(callable(replacing) and replacing(slot))


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services
        self._r = agentports_reserve.of(services)

    def is_spare(self, gw):
        return bool(self._s.rt_is_spare(gw)) if hasattr(self._s, "rt_is_spare") else None

    def guest_spare(self):
        return self._s.guest_rf_spare() if callable(getattr(self._s, "guest_rf_spare", None)) else None

    def peer_slot(self):
        return self._s.rt_peer_slot() if callable(getattr(self._s, "rt_peer_slot", None)) else None

    def spare_verdict(self, gw, active: bool) -> str:
        return self._r.spare(int(gw.id), active).verdict

    def spare_yields(self, akey, ups: dict):
        return bool(self._s._rt_spare_yields(akey, ups)) if hasattr(self._s, "_rt_spare_yields") else None

    def is_peer_slot(self, gw):
        return bool(self._s.rt_is_peer_slot(gw)) if hasattr(self._s, "rt_is_peer_slot") else None

    def no_backup_why(self):
        return self._s.reserve_rf_no_backup_why() if hasattr(self._s, "reserve_rf_no_backup_why") else None

    def peer_name(self) -> str:
        return self._s.reserve_peer_name()


def _admin(admin: int | None) -> int:
    """Профиль администратора для выборок слоя базы: нет его — номер, которого нет ни у кого."""
    return 0 if admin is None else int(admin)


class _Devices:
    def __init__(self, services) -> None:
        self._s = services

    def client(self, profile: int):
        return self._s.db.get_client(profile)

    def clients(self) -> list:
        return self._s.db.list_clients()

    def owned(self, profile: int) -> list:
        return self._s.db.list_devices(profile)

    def held(self, profile: int) -> list:
        return self._s.db.list_held_devices(profile)

    def lent_out(self, profile: int) -> list:
        return self._s.db.list_lent_out_devices(profile)

    def counts(self, profile: int, admin: int | None) -> tuple[int, int]:
        return self._s.db.routing_device_counts(profile, admin_profile=_admin(admin))

    def subject(self, profile: int, admin: int | None) -> list:
        return self._s.db.list_routing_devices(profile, admin_profile=_admin(admin))

    def active_addresses(self, admin: int | None) -> dict:
        return self._s.db.routing_active_addresses(admin_profile=_admin(admin))

    def allowed_ids(self, admin: int | None) -> list[int]:
        return self._s.db.routing_allowed_client_ids(admin_profile=_admin(admin))

    def allow(self, profile: int, allowed: bool) -> None:
        self._s.db.update_client_fields(profile, routing_allowed=1 if allowed else 0)

    def owner_devices_on(self, profile: int) -> None:
        self._s.db.set_owner_devices_routing(profile, True)

    def device(self, device: int):
        return self._s.db.get_device(device)

    def pair(self, dev) -> list:
        return self._s._device_pair(dev)

    def set_on(self, device: int, on: bool) -> None:
        self._s.db.update_device_fields(device, routing_on=1 if on else 0)

    def link(self, client) -> str:
        from awgbot.util.textfmt import client_link
        return client_link(client)

    def participant(self, profile: int) -> int:
        from awgbot.domain.services import eventto
        return eventto.participant(self._s, profile)


class _Identity:
    def __init__(self, services) -> None:
        self._s = services

    def admin(self):
        return self._s.admin_client()


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def probe_slot(self, gw, active: bool) -> str:
        return self._s._probe_slot(gw, active=active)

    def read_cache(self, kind: str) -> list[str]:
        return self._s._routing_read_cache(kind)

    def idle_probe_interval(self) -> float:
        return self._s._rt_idle_probe_interval()

    def standby_interval(self) -> int:
        return self._s._rt_standby_interval()

    def window_size(self) -> int:
        return self._s._rt_window_size()

    def reconcile(self) -> None:
        self._s.reconcile_routing()

    def available(self) -> bool:
        return self._s.routing_available()

    def engaged(self) -> bool:
        return self._s.routing_engaged()

    def probe(self) -> str:
        return self._s.routing_probe()


class _ActiveHooks:
    def __init__(self, services) -> None:
        self._s = services

    def rt_slots(self) -> list:
        return self._s.rt_slots()

    def switch_wait(self) -> float:
        # значение класса прежнего слоя: тесты подменяют его на экземпляре
        return self._s.SWITCH_WAIT_S

    def link_ok(self) -> bool:
        return self._s.routing_link_ok()


def conf() -> Conf:
    return Conf(admin_id=config.ADMIN_ID, data_dir=config.DATA_DIR, lists_urls=tuple(config.ROUTING_LISTS_HOME_URLS),
                enabled=bool(config.ROUTING_ENABLED), gw_interface=config.ROUTING_GW_INTERFACE,
                set_src_prefix=config.ROUTING_SET_SRC_PREFIX, set_user_prefix=config.ROUTING_SET_USER_PREFIX,
                guest=bool(config.GUEST))


def live(services) -> Live:
    """Память процесса экземпляра `services` — одна, сколько бы раз модуль ни собрался."""
    windows = services.__dict__.setdefault("_rt_windows", {})
    return services.__dict__.setdefault("_rt_live", Live(windows=windows))


def ports(services) -> Ports:
    from awgbot.common import settings
    from awgbot.infra import routing
    return Ports(routing=routing, settings=settings, host=_Host(), slots=_Slots(services), reserve=_Reserve(services),
                 devices=_Devices(services), identity=_Identity(services), conf=conf,
                 denylist=lambda: config.routing_denylist(), hooks=_Hooks(services), live=live(services),
                 active_hooks=_ActiveHooks(services))
