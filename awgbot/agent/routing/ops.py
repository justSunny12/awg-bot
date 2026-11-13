"""ops.py — доступ через шлюзы на сервере: разрешения и устройства, личные списки,
реконсиляция таблицы транзита, источники списков, живость слотов, активный слот
и переключение.

Тела — функциями по частям (`_access`, `_domains`, `_tables`, `_sources`,
`_probes`, `_window`, `_tick`, `_announce`, `_coldstart`, `_active`, тексты — `_texts`);
здесь — исполнитель с прежними именами для прежнего слоя (ответы — прежние,
уведомления — `Notification` прежними словами) и операции договора (`api.py`)
в его типах.

Шаги, которые прежний слой даёт подменить на своём экземпляре (зонд слота, окно,
сроки зондов, реконсиляция, кэш списков, признаки «доступна», «задействована»,
замер активного; состав слотов, ожидание замка переключения, «линк в порядке» —
портом `ActiveHooks`), тело зовёт через порт: метод с прежним именем здесь идёт
в порт, а тело шага — `own_…`, его и зовёт прежний метод.
"""
from __future__ import annotations

from typing import Any, Callable, Final, Iterable, Optional, TypeVar

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.transit import Notification
from awgbot.agent.routing import (_access, _active, _api, _coldstart, _domains, _probes, _reads, _sources, _tables,
                                  _tick, _window)
from awgbot.agent.routing._domains import Added
from awgbot.agent.routing._ports import (ActiveHooks, Conf, Devices, Facade, Host, Hooks, Identity, Ports,
                                         ProvisionFailed, Reserve, Settings, Slots)
from awgbot.agent.routing.live import Live
from awgbot.agent.routing.model import (AdminShown, Counts, DeviceSwitch, Domain, Domains, DomainsAdded,
                                       Grantable, Panel, Params, Probe, RoutingState, Shown, Tell)
from awgbot.agent.routing.store import Store
from awgbot.agent.slots.model import SlotId

__all__ = ["ActiveHooks", "Conf", "Devices", "Facade", "Host", "Hooks", "Identity", "Ports", "ProvisionFailed",
           "Reserve", "Routing", "Settings", "Slots"]

T = TypeVar("T")


class Routing:
    # ключи состояния и числа — прежние
    _RT_LINK_KEY = "routing_link_ok"
    _RT_STREAK_KEY = "routing_link_up_streak"
    _RT_UP_STREAK = 3                     # хороших замеров подряд: «стабильно жив»
    # «НЕДОСТУПЕН» — одно понятие на гашение, переключение и письмо админу:
    # скользящее окно последних замеров (failover.window_samples, 10),
    # в нём неуспешных не меньше, чем допускает порог доступности
    # (failover.min_availability, 50 % → 5 из 10), подряд или вразнобой.
    # Стрика «плохих подряд» нет вовсе: гашение и переключение всегда в одном
    # такте, а частичная недоступность видна так же, как полная.
    #
    # Цена названа и принята: пока окно набирает неудачи, помеченный трафик
    # уходит в тоннель, который никуда не ведёт, — до двух с половиной минут при
    # полном отказе. Одиночный плохой замер и так не шум: внутри него зонд
    # делает две попытки к двум целям с таймаутом 4 с.
    _RT_ANNOUNCED_KEY = "routing_link_announced"
    _RT_LISTS_NEXT_KEY = "routing_lists_next"       # момент следующего похода за списками (с джиттером)
    _RT_LISTS_KEY = "routing_lists_updated_at"
    _RT_HOLD_KEY = _active.RT_HOLD_KEY
    _RT_PEER_SLOT = 29                 # слот «шлюзы второго сервера» (reserve/rfpeer): объявления — свои
    _RT_BOOT_KEY = "routing_host_boot_id"      # boot_id хоста, виденный ботом
    _RT_ACTIVE_KEY = _active.RT_ACTIVE_KEY
    _RT_SWITCHED_KEY = _active.RT_SWITCHED_KEY
    # Реконсиляция упала. Отдельный ключ, а не флаг рядом с источниками: там
    # «списки застыли», здесь «примениться не удалось», и чинятся они в разных
    # местах. Хранится текст ошибки — он же и есть половина диагноза.
    _RT_INFRA_BAD = "rt_infra_bad"
    _RT_INFRA_ANNOUNCED = "rt_infra_announced"

    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        self.events: Final = events               # объявления такта, обвязки и источников — событиями
        self.live: Final = ports.live if ports.live is not None else Live()

    # ── время и администратор ───────────────────────────────────────────────
    def elapsed(self, moment: str) -> float:
        """Секунд от момента хранения до «сейчас» по абсолютному времени; не разбирается — `ValueError`."""
        return self.clock.now().timestamp() - self.clock.parse(moment).timestamp()

    def admin_profile(self) -> int | None:
        """Профиль администратора по ответу идентичности; `None` — ещё не создан."""
        admin = self.p.identity.admin()
        return None if admin is None else int(admin.id)

    # ── шаги, которые прежний слой подменяет на своём экземпляре ────────────
    def _hook(self, via: Callable[[Hooks], T], own: Callable[[], T]) -> T:
        return via(self.p.hooks) if self.p.hooks is not None else own()

    def _probe_slot(self, gw: Any, *, active: bool) -> str:
        return self._hook(lambda h: h.probe_slot(gw, active), lambda: self.own_probe_slot(gw, active=active))

    def _routing_read_cache(self, kind: str) -> list[str]:
        return self._hook(lambda h: h.read_cache(kind), lambda: self.own_routing_read_cache(kind))

    def _rt_idle_probe_interval(self) -> float:
        return self._hook(lambda h: h.idle_probe_interval(), self.own_rt_idle_probe_interval)

    def _rt_standby_interval(self) -> int:
        return self._hook(lambda h: h.standby_interval(), self.own_rt_standby_interval)

    def _rt_window_size(self) -> int:
        return self._hook(lambda h: h.window_size(), self.own_rt_window_size)

    def reconcile_routing(self) -> None:
        self._hook(lambda h: h.reconcile(), self.own_reconcile_routing)

    def routing_available(self) -> bool:
        return self._hook(lambda h: h.available(), self.own_routing_available)

    def routing_engaged(self) -> bool:
        return self._hook(lambda h: h.engaged(), self.own_routing_engaged)

    def routing_probe(self) -> str:
        return self._hook(lambda h: h.probe(), self.own_routing_probe)

    def _active_hook(self, via: Callable[[ActiveHooks], T], own: Callable[[], T]) -> T:
        return via(self.p.active_hooks) if self.p.active_hooks is not None else own()

    def rt_slots(self) -> list[Any]:
        return self._active_hook(lambda h: h.rt_slots(), self.own_rt_slots)

    def switch_wait(self) -> float:
        return self._active_hook(lambda h: h.switch_wait(), lambda: _active.SWITCH_WAIT_S)

    def link_ok(self) -> bool:
        return self._active_hook(lambda h: h.link_ok(), self.routing_link_ok)

    # тела этих шагов
    def own_probe_slot(self, gw: Any, *, active: bool) -> str:
        return _probes._probe_slot(self, gw, active=active)

    def own_routing_read_cache(self, kind: str) -> list[str]:
        return _tables._routing_read_cache(self, kind)

    def own_rt_idle_probe_interval(self) -> float:
        return _probes._rt_idle_probe_interval(self)

    def own_rt_standby_interval(self) -> int:
        return _probes._rt_standby_interval(self)

    def own_rt_window_size(self) -> int:
        return _window._rt_window_size(self)

    def own_reconcile_routing(self) -> None:
        _tables.reconcile_routing(self)

    def own_routing_available(self) -> bool:
        return _access.routing_available(self)

    def own_routing_engaged(self) -> bool:
        return _probes.routing_engaged(self)

    def own_routing_probe(self) -> str:
        return _probes.routing_probe(self)

    def own_rt_slots(self) -> list[Any]:
        return _active.rt_slots(self)

    # ── активный слот и переключение ────────────────────────────────────────
    def active_gateway(self, slots: list[Any] | None = None) -> Any:
        return _active.active_gateway(self, slots)

    def gateway_switch(self, slot_id: int, *, manual: bool, wait: bool = False) -> Any:
        return _active.gateway_switch(self, slot_id, manual=manual, wait=wait)

    def routing_admin_status(self) -> Optional[dict[str, Any]]:
        return _active.routing_admin_status(self)

    # ── обвязка, разрешение, устройства ─────────────────────────────────────
    def routing_provisioned(self) -> bool:
        return _access.routing_provisioned(self)

    def routing_provision(self) -> str:
        return _access.routing_provision(self)

    def routing_status(self) -> tuple[bool, str]:
        return _access.routing_status(self)

    def routing_grantable_clients(self) -> list[Any]:
        return _access.routing_grantable_clients(self)

    def routing_allowed_for(self, client: Any) -> bool:
        return _access.routing_allowed_for(self, client)

    def routing_client_visible(self, client: Any) -> bool:
        return _access.routing_client_visible(self, client)

    def routing_device_counts(self, client_id: int) -> tuple[int, int]:
        return _access.routing_device_counts(self, client_id)

    def routing_devices(self, client_id: int) -> list[Any]:
        return _access.routing_devices(self, client_id)

    def routing_lent_out(self, client_id: int) -> list[Any]:
        return _access.routing_lent_out(self, client_id)

    def routing_profile_on(self, client_id: int) -> bool:
        return _access.routing_profile_on(self, client_id)

    def routing_health_for_client(self, client: Any) -> Optional[bool]:
        return _access.routing_health_for_client(self, client)

    def set_routing_allowed_many(self, client_ids: Iterable[int], allowed: bool) -> list[Notification]:
        return _access.set_routing_allowed_many(self, client_ids, allowed)

    def set_routing_device(self, device_id: int, on: bool) -> None:
        _access.set_routing_device(self, device_id, on)

    def set_routing_devices(self, changes: dict[Any, Any]) -> int:
        return _access.set_routing_devices(self, changes)

    # ── личный список ───────────────────────────────────────────────────────
    def routing_domains(self, client_id: int) -> list[str]:
        return _domains.routing_domains(self, client_id)

    def routing_add_domains(self, client_id: int, text: str) -> Added:
        return _domains.routing_add_domains(self, client_id, text)

    def routing_remove_domain(self, client_id: int, domain: str) -> bool:
        return _domains.routing_remove_domain(self, client_id, domain)

    def routing_clear_domains(self, client_id: int) -> int:
        return _domains.routing_clear_domains(self, client_id)

    # ── реконсиляция и списки ───────────────────────────────────────────────
    def _routing_write_cache(self, kind: str, items: Iterable[str]) -> None:
        _tables._routing_write_cache(self, kind, items)

    def routing_infra_alerts(self) -> list[Notification]:
        return _tables.routing_infra_alerts(self)

    def routing_source_alerts(self) -> list[Notification]:
        return _sources.routing_source_alerts(self)

    def routing_update_lists(self, force: bool = False) -> int:
        return _sources.routing_update_lists(self, force)

    def routing_lists_info(self) -> dict[str, Any]:
        return _sources.routing_lists_info(self)

    # ── зонды и живость ─────────────────────────────────────────────────────
    def routing_link_ok(self) -> bool:
        return _probes.routing_link_ok(self)

    def _rt_probe_targets(self) -> tuple[list[Any], int]:
        return _probes._rt_probe_targets(self)

    def _standby_forget(self, slot_id: int) -> None:
        _probes._standby_forget(self, slot_id)

    def _probe_slots(self, slots: list[Any], active: Any) -> dict[Any, str]:
        return _probes._probe_slots(self, slots, active)

    def _rt_keys(self, slot_id: Any) -> tuple[str, str]:
        return _window._rt_keys(self, slot_id)

    def _rt_window_push(self, slot_id: Any, good: bool) -> None:
        _window._rt_window_push(self, slot_id, good)

    def _rt_window_reset(self, slot_id: Any = None) -> None:
        _window._rt_window_reset(self, slot_id)

    def _rt_window(self, slot_id: Any) -> list[bool]:
        return _window._rt_window(self, slot_id)

    def _rt_fail_need(self) -> int:
        return _window._rt_fail_need(self)

    def _rt_unavailable(self, slot_id: Any) -> bool:
        return _window._rt_unavailable(self, slot_id)

    def _rt_dead(self, slot_id: Any) -> bool:
        return _window._rt_dead(self, slot_id)

    def routing_monitor_info(self) -> dict[str, Any]:
        return _window.routing_monitor_info(self)

    def routing_liveness_tick(self) -> list[Notification]:
        return _tick.routing_liveness_tick(self)

    def routing_cold_start(self) -> Optional[Any]:
        return _coldstart.routing_cold_start(self)

    def routing_startup_lines(self) -> list[str]:
        return _coldstart._routing_startup_lines(self)

    def state(self) -> RoutingState:
        return _api.state(self)

    def provision(self) -> str:
        return _api.provision(self)

    def probe(self) -> Probe | None:
        return _api.probe(self)

    def switch(self, slot: SlotId) -> None:
        _api.switch(self, slot)

    def profiles_put(self, profiles: list[ProfileId], allowed: bool, notify: bool = False) -> list[Tell]:
        return _api.profiles_put(self, profiles, allowed, notify)

    def counts(self, profile: ProfileId) -> Counts:
        on, total = self.routing_device_counts(profile)
        return Counts(on=on, total=total)

    def device_put(self, device: DeviceId, on: bool) -> None:
        _api.device_put(self, device, on)

    def devices_put(self, changes: list[DeviceSwitch]) -> int:
        return _api.devices_put(self, changes)

    def health(self, profile: ProfileId) -> bool | None:
        return self.routing_health_for_client(self.p.devices.client(profile))

    def subject_put(self, profile: ProfileId, changes: list[DeviceSwitch]) -> int:
        return _api.subject_put(self, profile, changes)

    def shown(self, profile: ProfileId) -> Shown:
        return _reads.shown(self, profile)

    def panel(self, profile: ProfileId) -> Panel:
        return _reads.panel(self, profile)

    def grantable(self) -> list[Grantable]:
        return _reads.grantable(self)

    def admin_shown(self) -> AdminShown:
        return _reads.admin_shown(self)

    def params(self) -> Params:
        return _reads.params(self)

    def domains(self, profile: ProfileId) -> Domains:
        return self.routing_domains(profile)

    def domains_add(self, profile: ProfileId, entries: list[str]) -> DomainsAdded:
        return _api.domains_add(self, profile, entries)

    def domain_remove(self, profile: ProfileId, domain: Domain) -> bool:
        return self.routing_remove_domain(profile, domain)

    def domains_clear(self, profile: ProfileId) -> int:
        return self.routing_clear_domains(profile)

    def lists_refresh(self, force: bool = False) -> int:
        _api.host_only(self)
        return int(self.routing_update_lists(force))

    def on_enabled(self) -> None:
        """Реакция на запись выключателя доступа модулем настроек: наборы и цепочка — к новому
        значению сразу, не дожидаясь такта (прежде сверку звал экран после записи)."""
        self.reconcile_routing()
