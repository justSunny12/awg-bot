"""
agentports_slots_chan.py — порты канала конфигурации слотов агента над прежним слоем.

Каждая операция зовёт прежний метод `services` по имени в момент вызова: тесты
и сборки подменяют методы на экземпляре (`gwlink_session`, `gwlink_snapshot`,
`gwcfg_link_conf`, `smb_tunnel_sync`, `_lan_env`, `gw_bot_token`, …), и подмена
доходит до модуля; форма вызова — та же, что у прежнего тела (подмены в тестах —
узкие `lambda`). Хост — через прежние фасады `infra` и функции прежнего пакета
канала, которые читают файлы под его подменой `open` (`gwchannel/cfg.py`,
`gwchannel/feeds.py`); отказ службы хоста резолверу администратора порт отдаёт
модулю его исключением с теми же словами. Настройки читаются при каждом обращении.
Состояние шлюза в наборе обновлений снимает модуль обновлений агента своим хранилищем.

Гостевой экземпляр модуль собирает так же: прежние методы отвечали по его же базе.
Объекту прежнего слоя без агента (сборщик эталонов провода собирает примесь
канала на заглушке базы) модуль собирается над ним самим — `standalone`.
"""
from __future__ import annotations

import contextlib
import dataclasses
from typing import Any, Iterator, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.slots.chan.live import DNS_FAIL
from awgbot.agent.slots.chan.ops import Chan, DnsError, Ports
from awgbot.common import config, settings
from awgbot.domain.services import agentports_reserve


class _Slots:
    def __init__(self, services) -> None:
        self._s = services

    def gateway(self, slot: int):
        return self._s.db.gateway(slot)

    def gateways(self) -> Sequence[Any]:
        return self._s.db.gateways()

    def device(self, device: int):
        return self._s.db.get_device(device)

    def twin(self, device: int):
        return self._s.db.twin_of_device(device)

    def lan_env(self, gw) -> dict:
        return self._s._lan_env(gw)

    def ssh_allow(self):
        return self._s._gw_ssh_allow()

    def uplink_conf(self, dev) -> str:
        return self._s.gateway_uplink_conf(dev)

    def bot_token(self, slot: int):
        return self._s.gw_bot_token(slot)

    def token_pushed(self, slot: int, token: str) -> bool:
        return self._s.gateway_token_pushed(slot, token)

    def bot_off(self, slot: int) -> bool:
        return self._s.gateway_bot_is_off(slot)

    def bot_identity(self, slot: int):
        return self._s.gw_bot_identity(slot)

    def display(self, gw) -> str:
        return self._s._gw_display(gw)

    def link(self, gw) -> str:
        return self._s._gw_link(gw)

    def peer_nets(self, slot: int):
        return self._s.gateway_peer_nets(slot)

    def twinned(self, gw, items):
        return self._s.lan_items_twinned(gw, items)

    def claim(self, token: str):
        return self._s.gateway_claim(token)

    def firewall_refresh(self) -> None:
        self._s._gw_firewall_refresh()

    def slot_keys(self, slot: int, *, when: str | None = None, part: str | None = None) -> list[str]:
        from awgbot.domain.services.gateway_link import slotkeys
        return [slotkeys.key(name, slot) for name in slotkeys.names(when=when, part=part)]

    def channel_touch(self) -> None:
        self._s._channel_touch()


class _Mail:
    def __init__(self, services) -> None:
        self._s = services

    def account(self):
        return self._s.email_account()


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services
        self._r = agentports_reserve.of(services)

    def snapshot_in(self, slot: int, quo) -> None:
        self._r.snapshot_in(slot, quo)

    def address_seen(self, gateway: dict, seen: str, own: str) -> None:
        # отметка «сказано» — одна на адрес с наблюдением второго сервера пары: её ведёт тело резерва
        said = getattr(self._s, "reserve_self_seen_in", None)
        if said is not None:
            said(seen, "", gateway=gateway, own=own)

    def section(self, gw):
        return self._r.section(gw)

    def quorum(self, gw):
        return self._r.quorum(gw)


class _Backups:
    def __init__(self, services) -> None:
        self._s = services

    def event(self, kind: str, slot: int | None = None) -> None:
        # без номера слота, когда событие не о слоте: подмены в тестах — по прежней форме вызова
        if slot is None:
            self._s.backup_event_mark(kind)
        else:
            self._s.backup_event_mark(kind, slot=slot)


class _Updates:
    """Состояние шлюза в наборе — модулю обновлений агента: он владеет ключом и снимает его сам."""

    def __init__(self, services) -> None:
        self._s = services

    def forget(self, slot: int) -> None:
        self._s.agent.updates.slot_drop(slot)


class _DbUpdates:
    """То же у объекта без агента (заглушка базы сборщика эталонов провода): модуля
    обновлений у него нет — ключ набора снимается его базой, как прежде."""

    def __init__(self, db) -> None:
        self._db = db

    def forget(self, slot: int) -> None:
        from awgbot.domain.fleet import state as fleet_state
        from awgbot.domain.services.gateway_link import slotkeys
        self._db.set_state(slotkeys.key(fleet_state._FLEET_SLOT_KEY, slot), "")


_OWN_IP_TTL = 600.0            # с: разрешённый собственный адрес помнится
_OWN_IP_RETRY = 60.0           # с: после неудачи имя не спрашивается снова
_OWN_IP_TIMEOUT = 3.0          # с: потолок разрешения имени


class _Host:
    def __init__(self, services) -> None:
        self._s = services
        self._own_ip: tuple[str, str, float] | None = None    # (имя, адрес, когда) — последнее разрешение

    def link_source(self, link_if: str) -> str:
        # конфиги линка читает прежний пакет: тесты подменяют `open` его модуля
        from awgbot.domain.services.gwchannel import cfg
        return cfg._link_source(link_if)

    def live_port(self, gw) -> int:
        from awgbot.domain.services.gwchannel import cfg
        return cfg._live_port(gw)

    def own_host(self) -> str:
        from awgbot.domain.services.gwchannel import cfg
        return cfg._own_host()

    def own_ip(self) -> str:
        # имя разрешается системным резолвером с потолком; ответ помнится (свой адрес меняется редко),
        # неудача — недолго: вопрос задаётся на каждый снимок шлюза
        import ipaddress
        import time
        from awgbot.util import nets
        host = self.own_host()
        try:
            return str(ipaddress.IPv4Address(host))
        except ValueError:
            pass
        if not host:
            return ""
        now = time.monotonic()
        had = self._own_ip
        if had is not None and had[0] == host and now - had[2] < (_OWN_IP_TTL if had[1] else _OWN_IP_RETRY):
            return had[1]
        ip = str(nets.resolve4(host, _OWN_IP_TIMEOUT) or "")
        self._own_ip = (host, ip, now)
        return ip

    def hostname(self) -> str:
        from awgbot.domain.services.gwchannel import cfg
        return cfg._hostname()

    def channel_port(self) -> int:
        from awgbot.util import gwlink
        return gwlink.channel_port()

    def sent_at(self, ts) -> str:
        from awgbot.domain.services.gwchannel.snapshot import SnapshotMixin
        return SnapshotMixin._gwlink_sent_at(ts)

    def check_uplink(self, value: dict) -> None:
        from awgbot.domain import gwcfg
        gwcfg.check_uplink(value)

    def handshake_age(self, link_if: str):
        from awgbot.infra import routing
        return routing.link_handshake_age(link_if)

    def fetch(self, url: str):
        from awgbot.infra import routing
        return routing.fetch(url, timeout=10)

    def awg_generation(self):
        from awgbot.infra import awglock
        return awglock.generation()

    def jitter(self, seconds: float) -> float:
        from awgbot.util import backoff
        return backoff.jitter(seconds)

    def feeds(self) -> dict:
        return self._s.gwlink_lan_feeds()

    def feeds_stamp(self):
        try:
            st = self._s._lan_feeds_path().stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_ino, st.st_size)

    def feeds_write(self, text: str) -> None:
        path = self._s._lan_feeds_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)


def _dns(fn):
    from awgbot.infra import admindns
    try:
        return fn()
    except admindns.AdminDnsError as e:
        raise DnsError(str(e)) from None


class _Dns:
    def admin_installed(self) -> bool:
        from awgbot.infra import admindns
        return admindns.installed()

    def admin_serving(self) -> bool:
        from awgbot.infra import admindns
        return admindns.serving()

    def admin_ensure(self, addr: str) -> None:
        from awgbot.infra import admindns
        _dns(lambda: admindns.ensure(addr))

    def admin_records(self, items, nets, feed: str) -> None:
        from awgbot.infra import admindns
        _dns(lambda: admindns.apply_records(items, nets, feed))

    def intercept_refresh(self) -> bool:
        from awgbot.infra import admindns
        return _dns(lambda: admindns.intercept_refresh())

    def admin_probe(self) -> bool:
        from awgbot.infra import admindns
        return admindns.probe()

    def admin_addr(self) -> str:
        from awgbot.infra import admindns
        return admindns.addr()

    def resolver_installed(self) -> bool:
        from awgbot.infra import resolver
        return resolver.installed()

    def resolver_addrs(self):
        from awgbot.infra import resolver
        return resolver.listen_addrs()

    def filter_on(self) -> bool:
        from awgbot.infra import nftguard
        return nftguard.enabled()

    def tunnel_nets(self):
        from awgbot.infra import nftguard
        return nftguard.tunnel_nets()


class _Site:
    def subnet_cidr(self):
        return settings.get("app.network.subnet_cidr", f"{config.SUBNET_PREFIX}.0/24")

    def keepalive(self):
        return settings.get("app.client_config.keepalive_seconds", config.KEEPALIVE_SECONDS)

    def lists_refresh_hours(self):
        return settings.get("app.routing.lists_refresh_hours", 6)

    def smb_on(self):
        from awgbot.domain.services.gwchannel import smbtunnel
        return settings.get(smbtunnel.SETTING, False)

    def smb_set(self, on: bool) -> None:
        from awgbot.domain.services.gwchannel import smbtunnel
        settings.set_value(smbtunnel.SETTING, bool(on))

    @property
    def settings_error(self) -> type[Exception]:
        # отказ записи уходит прежнему слою как есть: экран ловит его своим типом
        return settings.SettingsWriteError

    def server_host(self) -> str:
        return config.SERVER_HOST

    def admin_id(self) -> int:
        return config.ADMIN_ID

    def routing_enabled(self) -> bool:
        return config.ROUTING_ENABLED

    def smb_fail_pause(self) -> float:
        # пауза — атрибут прежнего модуля: тесты сжимают её там
        from awgbot.domain.services.gwchannel import smbtunnel
        return smbtunnel._FAIL_PAUSE_S

    def guest(self) -> bool:
        return bool(config.GUEST)

    def on_host_change(self, changed) -> None:
        # реакция настроек: срабатывает и на перечитывание файла наблюдателем, и на запись операцией
        def hook(_key, _value) -> None:
            changed()
        settings.on_change("app.network.self_host", hook)
        settings.on_change("app.network.server_host", hook)


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def has(self, name: str) -> bool:
        return hasattr(self._s, name)

    def session(self, slot: int) -> dict:
        return self._s.gwlink_session(slot)

    def snapshot(self, slot: int) -> dict:
        return self._s.gwlink_snapshot(slot)

    def agent_caps(self, slot: int) -> list[str]:
        return self._s.gwlink_agent_caps(slot)

    def env(self, gw) -> dict:
        return self._s.gwcfg_env(gw)

    def link_conf(self, gw, env: dict) -> str:
        return self._s.gwcfg_link_conf(gw, env)

    def link_error(self, slot: int) -> str:
        return self._s.gwcfg_link_error(slot)

    def mail(self):
        return self._s.gwcfg_mail()

    def smb_items(self) -> list[dict]:
        return self._s.smb_tunnel_items()

    def smb_sync(self, force: bool = False) -> bool:
        # без аргумента, когда не принудительно: подмены в тестах — `lambda: …` и `boom(force=False)`
        return self._s.smb_tunnel_sync(force=True) if force else self._s.smb_tunnel_sync()

    def silence_put(self, value: str) -> None:
        # отметку пишет база прежнего слоя: тесты считают её записи подменой `db.set_state`
        self._s.db.set_state(DNS_FAIL, value)


class _Identity:
    def __init__(self, services) -> None:
        self._s = services

    def admin_descriptor(self):
        admin = self._s.agent.identity.admin()
        if admin is None:
            return None
        out = []
        for b in admin.bindings:
            if b.provider != "telegram":
                continue
            entry = {"p": "telegram", "s": str(b.subject)}
            if b.handle:
                entry["h"] = str(b.handle)
            out.append(entry)
        return out


def ports(services) -> Ports:
    return Ports(slots=_Slots(services), mail=_Mail(services), reserve=_Reserve(services),
                 backups=_Backups(services), host=_Host(services), dns=_Dns(), site=_Site(), hooks=_Hooks(services),
                 updates=_Updates(services), identity=_Identity(services))


class _DbState:
    """Хранилище модуля над базой прежнего слоя объекта без агента (заглушка базы
    сборщика эталонов провода): те же ключи и значения, правила записи — её."""

    def __init__(self, db) -> None:
        self._db = db

    def get(self, key: str):
        return self._db.get_state(key)

    def put(self, key: str, value: str) -> bool:
        return bool(self._db.set_state(key, value))

    def json(self, key: str, default):
        return self._db.get_state_json(key, default)

    @contextlib.contextmanager
    def tx(self) -> Iterator[None]:
        with self._db.transaction():
            yield


def standalone(obj) -> Chan:
    """Модуль канала над объектом прежнего слоя без агента: часы — те же, что у
    прежнего слоя, хранилище — над его базой."""
    from awgbot.util import timeutil
    return Chan(None, clock=Clock(now=lambda: timeutil.now()), ports=dataclasses.replace(ports(obj), updates=_DbUpdates(obj.db)),
                store=_DbState(obj.db))
