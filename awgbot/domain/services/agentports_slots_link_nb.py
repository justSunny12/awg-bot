"""
agentports_slots_link_nb.py — порты модулей слотов сервера агента к прежнему слою:
соседние области (`Neighbors`) и шаги самих слотов, которые прежний слой даёт
подменить на своём экземпляре (`Hooks`).

Каждая операция зовёт прежний метод `services` по имени в момент вызова, формой
прежнего тела (те же позиционные и именованные аргументы: подмены в тестах —
узкие `lambda`). Прежний метод с тем же именем — переходник к модулю, тело модуля
он зовёт напрямую.
"""
from __future__ import annotations

from awgbot.domain.services import agentports_reserve


class Neighbors:
    def __init__(self, services) -> None:
        self._s = services

    def has(self, name):
        return callable(getattr(self._s, name, None))

    def bot_username(self):
        return self._s.bot_username

    def link(self, ref, label):
        return self._s._link(ref, label)

    def admin_client(self):
        return self._s.admin_client()

    def generate_config(self, device, *, for_bundle):
        return self._s.generate_config(device, for_bundle=for_bundle)

    def rt_unavailable(self, slot):
        return self._s._rt_unavailable(slot)

    def rt_bad_ticks(self, slot):
        return self._s._rt_bad_ticks(slot)

    def rt_up_streak(self):
        return self._s._RT_UP_STREAK

    def rt_hold_key(self):
        return self._s._RT_HOLD_KEY

    def rt_window_reset(self, slot) -> None:
        self._s._rt_window_reset(slot)

    def standby_forget(self, slot) -> None:
        self._s._standby_forget(slot)

    def routing_link_ok(self):
        return self._s.routing_link_ok()

    def slot_route_via(self, slot):
        return self._s._slot_route_via(slot)

    def reconcile_routing(self) -> None:
        self._s.reconcile_routing()

    def reconcile_ssh_access(self) -> None:
        self._s.reconcile_ssh_access()

    def firewall_apply(self) -> None:
        self._s._firewall_apply()

    def fw_sync(self) -> None:
        self._s._fw_sync()

    def channel_touch(self) -> None:
        self._s._channel_touch()

    def channel_rekey(self, slot):
        # слушатель канала процесса ставит себя на сервисы при подъёме (как channel_touch); его нет — не ушло
        fn = getattr(self._s, "channel_rekey", None)
        return bool(fn(slot)) if callable(fn) else False

    def channel_online(self, slot):
        fn = getattr(self._s, "channel_online", None)
        return bool(fn(slot)) if callable(fn) else False

    def smb_tunnel_sync(self, *, force):
        return self._s.smb_tunnel_sync(force=force)

    def reserve_after_gateway_change(self, why) -> None:
        agentports_reserve.of(self._s).after_gateway_change(agentports_reserve.gateway_change(why))

    def backup_event_mark(self, kind, slot) -> None:
        self._s.backup_event_mark(kind, slot)

    def gwlink_snapshot(self, slot):
        return self._s.gwlink_snapshot(slot)

    def gwlink_session(self, slot):
        return self._s.gwlink_session(slot)

    def gwlink_agent_caps(self, slot):
        return self._s.gwlink_agent_caps(slot)

    def gwlink_agent_outdated(self, slot):
        return self._s.gwlink_agent_outdated(slot)

    def gwlink_forget(self, slot) -> None:
        self._s.gwlink_forget(slot)

    def gwlink_card(self, gw, age):
        return self._s.gwlink_card(gw, age)

    def gwlink_services_card(self, gw):
        return self._s.gwlink_services_card(gw)

    def gwlink_own_card(self, gw):
        return self._s.gwlink_own_card(gw)

    def gwlink_config_drift_items(self, gw, *, cut):
        return self._s.gwlink_config_drift_items(gw, cut=cut)

    def gwlink_issued_env(self, gw):
        return self._s.gwlink_issued_env(gw)

    def gwcfg_ack(self, slot):
        return self._s.gwcfg_ack(slot)

    def gwcfg_doc(self, gw):
        return self._s.gwcfg_doc(gw)

    def gwkeep_card(self, slot, *, online):
        return self._s.gwkeep_card(slot, online=online)

    def drift_lines(self, items, *, html):
        from awgbot.domain.services.gwchannel import drift_lines
        return drift_lines(items, html=html)

    def cut(self, value):
        from awgbot.domain.services.gwchannel.common import _cut
        return _cut(value)

    def fleet_card(self, slot):
        return self._s.fleet_card(slot)

    def fleet_running(self):
        return self._s.fleet_running()

    def fleet_slot(self, slot):
        return self._s.fleet_slot(slot)

    def fleet_in_flight(self):
        from awgbot.domain.fleet.state import IN_FLIGHT
        return IN_FLIGHT

    def gwjoin(self, slot):
        return self._s.gwjoin(slot)

    def gwjoin_card(self, slot):
        return self._s.gwjoin_card(slot)

    def gwjoin_linked(self, slot) -> None:
        self._s.gwjoin_linked(slot)

    def gwjoin_active(self):
        return self._s.gwjoin_active()

    def gwjoin_slot_busy(self, slot):
        return self._s.gwjoin_slot_busy(slot)

    def gwjoin_replacing(self, slot):
        return self._s.gwjoin_replacing(slot)


class Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def run_link_script(self, mode, env) -> None:
        self._s._run_link_script(mode, env)

    def link_privkey(self, gw):
        return self._s._link_privkey(gw)

    def link_units_stale(self):
        return self._s._link_units_stale()

    def firewall_refresh(self) -> None:
        self._s._gw_firewall_refresh()

    def ensure_gateway_policy(self) -> None:
        self._s._ensure_gateway_policy()

    def slot_env(self, gw):
        return self._s._slot_env(gw)

    def lan_env(self, gw):
        return self._s._lan_env(gw)

    def switch_wait(self):
        return self._s.SWITCH_WAIT_S

    def rt_slots(self):
        return self._s.rt_slots()

    def active_gateway(self):
        return self._s.active_gateway()

    def gateway_first_slot(self):
        return self._s.gateway_first_slot()

    def gateway_next_slot(self):
        return self._s.gateway_next_slot()

    def routing_error(self):
        from awgbot.infra.routing import RoutingError
        return (RoutingError,)

    def gateway_switch(self, slot, *, manual, wait):
        return self._s.gateway_switch(slot, manual=manual, wait=wait)

    def gw_slot(self, slot):
        return self._s._gw_slot(slot)

    def gw_name(self, gw):
        return self._s._gw_name(gw)

    def gw_display(self, gw):
        return self._s._gw_display(gw)

    def gw_link(self, gw):
        return self._s._gw_link(gw)

    def gw_display_h(self, gw):
        return self._s._gw_display_h(gw)

    def gw_ping_forget(self, slot) -> None:
        self._s._gw_ping_forget(slot)

    def gateway_ping(self, slot):
        return self._s.gateway_ping(slot)

    def gateway_ping_cached(self, slot):
        return self._s.gateway_ping_cached(slot)

    def gateway_ping_failed_recently(self, slot):
        return self._s.gateway_ping_failed_recently(slot)

    def gateway_states(self):
        return self._s.gateway_states()

    def drift_pending(self, g, items):
        return self._s._gw_drift_pending(g, items)

    def drift_note(self, g):
        return self._s._gw_drift_note(g)

    def drift_text(self, g, pending, full):
        return self._s._gw_drift_text(g, pending, full)

    def drift_admin_lines(self, g, limit=None):
        # без предела — без аргумента: прежнее тело звало оба вида, подмены в тестах — по форме вызова
        if limit is None:
            return self._s._gw_admin_drift_lines(g)
        return self._s._gw_admin_drift_lines(g, limit=limit)

    def gateway_external_ip(self, slot):
        return self._s.gateway_external_ip(slot)

    def backup_event(self, slot, kind) -> None:
        self._s._backup_event(slot, kind)

    def slot_keys_forget(self, slot) -> None:
        # реестр слотовых ключей — у прежнего пакета (его же читают канал, копии и набор обновлений)
        from awgbot.domain.services.gateway_link import slotkeys
        slotkeys.forget(self._s.db, slot, slotkeys.names(when=slotkeys.SLOT))

    def gateway_rekey(self, slot):
        return self._s.gateway_rekey(slot)

    def gateway_rekey_active(self, slot):
        return self._s.gateway_rekey_active(slot)

    def gateway_rekey_abort(self, gw) -> None:
        self._s.gateway_rekey_abort(gw)

    def gateway_rekey_stage(self, slot, *, auto):
        return self._s.gateway_rekey_stage(slot, auto=auto)

    def gateway_rekey_next_body(self, slot, *, stage):
        return self._s.gateway_rekey_next_body(slot, stage=stage)

    def rekey_run(self, gw, mode, i1=None):
        if i1 is None:
            return self._s._rekey_run(gw, mode)
        return self._s._rekey_run(gw, mode, i1)

    def gateway_i1_line(self, slot):
        return self._s.gateway_i1_line(slot)

    def gateway_link_i1(self, gw):
        return self._s.gateway_link_i1(gw)

    def lan_off(self, *slots):
        return self._s.lan_off(*slots)

    def lan_space_problem(self):
        return self._s.lan_space_problem()

    def lan_twins(self, gw):
        return self._s.lan_twins(gw)

    def lan_space_card(self, gw):
        return self._s.lan_space_card(gw)

    def lan_map_ensure(self):
        return self._s.lan_map_ensure()

    def gateway_resolver_addr(self, gw):
        return self._s.gateway_resolver_addr(gw)

    def gateway_peer_nets(self, slot):
        return self._s.gateway_peer_nets(slot)

    def gateway_transit_slots(self):
        return self._s.gateway_transit_slots()

    def gw_bot_token(self, slot):
        return self._s.gw_bot_token(slot)

    def gw_token_env_info(self, slot):
        return self._s.gw_token_env_info(slot)

    def set_gw_bot_token(self, token, slot) -> None:
        self._s.set_gw_bot_token(token, slot)

    def forget_gw_bot_token(self, slot) -> None:
        self._s.forget_gw_bot_token(slot)

    def gw_bot_identity(self, slot):
        return self._s.gw_bot_identity(slot)
