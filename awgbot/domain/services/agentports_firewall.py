"""
agentports_firewall.py — порты модуля файервола агента над прежним слоем.

Служба хоста — её клиент (`infra.coreclient`): отказ уходит модулю исключением
порта с видом отказа, причиной и её словами (команда и хвост вывода). Факты
для сборки таблицы — прежние источники пакета `infra.nftguard` (их имена
подменяют тесты — подмены доходят и до модуля). Настройки файервола пишутся
под отметкой «своя правка»: наблюдатель настроек планировщика вторую
постановку за модулем не делает. Имена списка входа разрешает прежний резолв
пакета — с его кэшем процесса.

Гостевой экземпляр файерволом хоста не управляет: его сборка модуль не собирает.
"""
from __future__ import annotations

from typing import Callable, Sequence, TypeVar

from awgbot.agent.firewall.ops import Conf, Ports, Refused
from awgbot.common import config, settings
from awgbot.core.fw.host import render as core_render
from awgbot.core.fw.model import HostPut, HostSpec, HostState
from awgbot.infra import awg, coreclient, nftguard
from awgbot.infra.nftguard.sources import Sources
from awgbot.proto.errors import RemoteError

T = TypeVar("T")

_ALLOW = "app.firewall.ssh_allow"
_ENABLED = "app.firewall.enabled"


def _call(op: str, fn: Callable[[], T]) -> T:
    try:
        return fn()
    except RemoteError as e:
        data = getattr(e, "data", {}) or {}
        cmd, tail = data.get("cmd"), data.get("tail")
        detail = (str(cmd) + (f": {tail}" if tail else "")) if cmd else ""
        raise Refused(e.name, str(data.get("why") or ""), detail, op) from None
    except ValueError as e:                              # аргумент не по договору — до службы хоста не дошёл
        raise Refused("invalid", "argument", str(e), op) from None


def _guest(op: str) -> Refused:
    """Гостевой экземпляр службу хоста о файерволе не спрашивает (его сборка модуль и не собирает)."""
    return Refused("unavailable", "guest", "", op)


class _Core:
    def host_put(self, spec: HostSpec) -> HostPut:
        if config.GUEST:
            raise _guest("host_put")
        return _call("host_put", lambda: coreclient.fw().host_put(spec))

    def host_try(self, spec: HostSpec, seconds: int) -> None:
        if config.GUEST:
            raise _guest("host_try")
        _call("host_try", lambda: coreclient.fw().host_try(spec, int(seconds)))

    def host_try_end(self) -> bool:
        if config.GUEST:
            raise _guest("host_try_end")
        return bool(_call("host_try_end", lambda: coreclient.fw().host_try_end()))

    def host_state(self) -> HostState:
        if config.GUEST:
            raise _guest("host_state")
        return _call("host_state", lambda: coreclient.fw().host_state())


class _Settings:
    def __init__(self, services) -> None:
        self._s = services

    def allow(self) -> list[str]:
        return [str(x) for x in settings.get(_ALLOW, []) or []]

    def enabled(self) -> bool:
        return bool(nftguard.enabled())

    def put(self, *, allow: Sequence[str] | None = None, enabled: bool | None = None) -> None:
        with self._s._own_settings_change():             # таблицу ставит модуль: наблюдателю второй раз не нужно
            if allow is not None:
                settings.set_value(_ALLOW, list(allow))
            if enabled is not None:
                settings.set_value(_ENABLED, bool(enabled))


class _Host:
    def table(self, spec: HostSpec) -> str:
        return core_render.render(spec)

    def in_file(self, spec: HostSpec) -> bool:
        try:
            return bool(nftguard.read_file() == core_render.render(spec))
        except ValueError:
            return False

    def ufw(self) -> bool:
        return bool(nftguard.ufw_active())

    def firewalld(self) -> bool:
        return bool(nftguard.firewalld_active())

    def gate_retire(self) -> bool:
        try:
            return bool(awg.remove_legacy_ssh_gate())
        except awg.AwgError as e:
            raise Refused("failed", "", str(e), "gate") from None


def conf() -> Conf:
    return Conf(trial_seconds=int(nftguard.ROLLBACK_SECONDS))


def _resolve(name: str) -> Sequence[str]:
    return nftguard._resolve(name)                       # имя пакета — при каждом вызове: его подменяют тесты


def ports(services) -> Ports:
    sources = Sources(admin=lambda: services.db.admin_device_addresses(config.ADMIN_ID),
                      transit=lambda: services.gateway_transit_links(),
                      channel_extra=lambda: services.gwcfg_channel_ports()[1:])
    return Ports(core=_Core(), sources=sources, settings=_Settings(services), host=_Host(), conf=conf,
                 resolve=_resolve)
