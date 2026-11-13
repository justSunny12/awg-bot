"""
agentports_slots_join.py — порты модуля сопряжения шлюза агента над прежним слоем.

Каждая операция зовёт прежний метод `services` по имени в момент вызова: тесты
и сборки подменяют методы на экземпляре (`_run_link_script`, `_gw_firewall_refresh`,
`gw_bot_token`, `fleet_releases`, …), и подмена доходит до модуля. Шаги, которые
прежний слой подменяет у самого сопряжения (`gwjoin_all`, `_gwjoin_next_slot`,
`_gwjoin_kit`, `_new_id` пакета `gwjoin.issue`), модуль тоже зовёт через порт.
Отказ обвязки маршрута (`RoutingError`) порт отдаёт модулю его исключением с теми
же словами. Настройки читаются при каждом обращении.

Гостевой экземпляр модуль собирает так же: его прежние методы отвечали по его же базе.
"""
from __future__ import annotations

from typing import Any, Sequence

from awgbot.agent.slots.join.ops import Conf, Ports, PolicyError
from awgbot.common import config


class _Devices:
    def __init__(self, services) -> None:
        self._s = services

    def get(self, device: int):
        return self._s.db.get_device(device)

    def add(self, profile: int, name: str):
        return self._s.add_device(profile, name)

    def remove(self, device: int):
        return self._s.remove_device(device)


class _Identity:
    def __init__(self, services) -> None:
        self._s = services

    def admin(self):
        return self._s.admin_client()


def _policy(fn) -> None:
    from awgbot.infra import routing
    try:
        fn()
    except routing.RoutingError as e:
        raise PolicyError(str(e)) from None


class _Host:
    def __init__(self, services) -> None:
        self._s = services

    def link_script(self, mode: str, env: dict) -> None:
        self._s._run_link_script(mode, env)

    def drop_policy(self, slot: int, link_if: str) -> None:
        from awgbot.infra import routing
        _policy(lambda: routing.drop_slot_policy(slot, link_if))

    def invalidate_self_check(self) -> None:
        from awgbot.infra import routing
        _policy(lambda: routing.invalidate_self_check())

    def peer_endpoint(self, link_if: str):
        from awgbot.infra import routing
        return routing.link_peer_endpoint(link_if)

    def token(self, slot: Any, join_id: str, *, version: str = "", expires: str = "") -> str:
        # конфиги линка читает прежний пакет: тесты подменяют `open` его модуля
        return self._s._gwjoin_token(slot, join_id, version=version, expires=expires)

    def stamped(self, link_if: str) -> bool:
        return self._s._gwjoin_stamped(link_if)


class _Slots:
    def __init__(self, services) -> None:
        self._s = services

    def gateway(self, slot: int):
        return self._s.db.gateway(slot)

    def gateways(self) -> Sequence[Any]:
        return self._s.db.gateways()

    def by_device(self, device: int):
        return self._s.db.gateway_by_device(device)

    def update(self, slot: int, *, device_id: int) -> None:
        self._s.db.gateway_update(slot, device_id=device_id)

    def delete(self, slot: int) -> None:
        self._s.db.gateway_delete(slot)

    def env(self, slot: Any) -> dict:
        return self._s._slot_env(slot)

    def rekey(self, slot: int) -> dict:
        return self._s.gateway_rekey(slot)

    def rekey_abort(self, slot: Any) -> None:
        self._s.gateway_rekey_abort(slot)

    def rekey_stage(self, slot: int, *, auto: str) -> None:
        self._s.gateway_rekey_stage(slot, auto=auto)

    def rekey_next_body(self, slot: int):
        return self._s.gateway_rekey_next_body(slot)

    def link_forget(self, slot: int) -> None:
        self._s.gwlink_forget(slot)

    def snapshot(self, slot: int):
        return self._s.gwlink_snapshot(slot)

    def firewall_refresh(self, strict: bool = False) -> None:
        # без аргумента, когда не строго: подмены в тестах — `lambda: …`
        if strict:
            self._s._gw_firewall_refresh(strict=True)
        else:
            self._s._gw_firewall_refresh()

    def ensure_policy(self) -> None:
        _policy(lambda: self._s._ensure_gateway_policy())

    def channel_touch(self) -> None:
        self._s._channel_touch()

    def name(self, gw) -> str:
        return self._s._gw_name(gw)

    def slot_add(self, device: int, link_if: str, port: int, cidr: str, *, slot: int) -> None:
        self._s.gateway_slot_add(device, link_if, port, cidr, slot_id=slot)

    def device_replace(self, slot: int, device: int) -> None:
        self._s.gateway_device_replace(slot, device)

    def set_routing_device(self, device: int, on: bool) -> None:
        self._s.set_routing_device(device, on)

    def slot_forget(self, slot: int) -> None:
        self._s._slot_forget(slot)

    def bot_token(self, slot: int):
        return self._s.gw_bot_token(slot)

    def bot_identity(self, slot: int):
        return self._s.gw_bot_identity(slot)

    def token_mark(self, slot: int, token: str) -> None:
        from awgbot.domain import gwcfg
        self._s.db.set_state(self._s._gw_slot_key(self._s._TOKEN_PUSH_KEY, slot), gwcfg.token_print(token.strip()))

    def bot_choice(self, slot: int, off: bool) -> None:
        if off:
            self._s.gateway_bot_off(slot)
        elif self._s.gateway_bot_is_off(slot):
            self._s.db.set_state(self._s._gw_slot_key("gw_bot_off", slot), "")


class _Fleet:
    def __init__(self, services) -> None:
        self._s = services

    def running(self) -> bool:
        return self._s.fleet_running()

    def gw_target(self):
        return self._s.fleet_gw_target()

    def releases(self):
        return self._s.fleet_releases()

    def server_release_build(self) -> bool:
        return self._s.fleet_server_release_build()


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def all(self) -> list[dict]:
        return self._s.gwjoin_all()

    def next_slot(self) -> tuple[int, str, int, str]:
        return self._s._gwjoin_next_slot()

    def kit(self) -> bool:
        return self._s._gwjoin_kit()

    def new_id(self) -> str:
        from awgbot.domain.services.gwjoin import issue
        return issue._new_id()


class _Listener:
    """Слушатель канала процесса: он ставит себя на сервисы при подъёме (`channel_join`, как
    `channel_rekey`); его нет — шаг не сделан."""

    def __init__(self, services) -> None:
        self._s = services

    def _step(self, step: str, slot: int = 0, arg=0) -> None:
        fn = getattr(self._s, "channel_join", None)
        if callable(fn):
            fn(step, slot, arg)

    def wrong(self, slot: int, left: int) -> None:
        self._step("wrong", slot, left)

    def accepted(self, slot: int) -> None:
        self._step("accepted", slot)

    def refused(self, slot: int, why: str) -> None:
        self._step("refused", slot, why)

    def ensure(self) -> None:
        self._step("ensure")

    def rebind(self) -> None:
        self._step("rebind")


def conf(services) -> Conf:
    from awgbot.util import lanspace
    return Conf(gateways_max=config.ROUTING_GATEWAYS_MAX, link_ports=config.ROUTING_LINK_PORTS,
                link_cidrs=config.ROUTING_LINK_CIDRS, gw_interface=config.ROUTING_GW_INTERFACE,
                lan_slots=lanspace.MAX_SLOTS, updates_repo=config.UPDATES_REPO,
                installed_version=config.INSTALLED_VERSION, admin_id=config.ADMIN_ID,
                server_bot=getattr(services, "bot_username", "") or "", guest=bool(config.GUEST),
                admin=_admin_descriptor(services), adapters=_adapters(services))


def _admin_descriptor(services) -> list[dict]:
    """Привязки Telegram администратора сервера записями описателя; администратора нет — пусто."""
    admin = services.agent.identity.admin()
    out: list[dict] = []
    for b in (admin.bindings if admin is not None else ()):
        if b.provider != "telegram":
            continue
        entry = {"p": "telegram", "s": str(b.subject)}
        if b.handle:
            entry["h"] = str(b.handle)
        out.append(entry)
    return out


def _adapters(services) -> list[dict]:
    handle = str(getattr(services, "bot_username", "") or "")[:32]
    if not handle:
        return []
    return [{"p": "telegram", "handle": handle, "name": str(getattr(services, "bot_name", "") or "")[:64]}]


def ports(services) -> Ports:
    return Ports(devices=_Devices(services), identity=_Identity(services), host=_Host(services),
                 slots=_Slots(services), fleet=_Fleet(services), conf=lambda: conf(services), hooks=_Hooks(services),
                 listener=_Listener(services))
