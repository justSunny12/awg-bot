"""
agentports_resolver.py — порты модуля резолвера пользователей агента над прежним слоем.

Резолвер на хосте — прежний фасад `infra/resolver` (просьбы к службе хоста,
проба адреса запросом DNS, состояние юнита): порт зовёт его функции по имени
модуля при каждом вызове, поэтому подмены `resolver.*` в тестах доходят и до
модуля агента. Отказ фасада (`ResolverError`) — исключение порта `Refused` с
тем же текстом. Адреса DNS, подсеть пользователей и адрес двойников переезда —
настройки установки (`app.yaml`), их читает и пишет порт настроек при каждом
обращении.

Гостевой экземпляр резолвером пользователей не управляет: от управления его
закрывает перечень отказов гостя (`reserve/guest.py`), чтения экрана сервера
работают, как прежде.
"""
from __future__ import annotations

from awgbot.agent.resolver import ops as resolver_ops
from awgbot.common import config, settings
from awgbot.infra import resolver

_MIGRATION_DNS = "app.awg.migration_dns"


class Host:
    """Резолвер пользователей — фасадом `infra/resolver`."""

    def installed(self) -> bool:
        return resolver.installed()

    def is_private(self, addr: str) -> bool:
        return resolver.is_private(addr)

    def addr_of(self, prefix: str) -> str:
        return resolver.resolver_addr(prefix)

    def probe(self, addr: str) -> bool:
        return resolver.probe(addr)

    def unit_active(self) -> bool | None:
        return resolver.service_active()

    def listen(self, addr: str) -> None:
        try:
            resolver.add(addr)
        except resolver.ResolverError as e:
            raise resolver_ops.Refused(str(e)) from e

    def unlisten(self, addr: str) -> None:
        try:
            resolver.remove(addr)
        except resolver.ResolverError as e:
            raise resolver_ops.Refused(str(e)) from e

    def ensure_dropin(self) -> str:
        try:
            return resolver.ensure_dropin()
        except resolver.ResolverError as e:
            raise resolver_ops.Refused(str(e)) from e


class Settings:
    """Настройки резолвера — `common.settings` (горячо: правка из чата действует сразу)."""

    def dns(self) -> tuple[str, str]:
        return (str(settings.get("app.client_config.dns1", config.DNS1) or "").strip(),
                str(settings.get("app.client_config.dns2", config.DNS2) or "").strip())

    def dns_put(self, addr: str) -> None:
        settings.set_value("app.client_config.dns1", addr)
        settings.set_value("app.client_config.dns2", addr)

    def subnet_prefix(self) -> str:
        return str(settings.get("app.network.subnet_prefix", config.SUBNET_PREFIX) or "")

    def migration_dns(self) -> str:
        return str(settings.get(_MIGRATION_DNS, "") or "").strip()

    def migration_dns_put(self, addr: str) -> None:
        settings.set_value(_MIGRATION_DNS, addr)


def ports(services=None) -> resolver_ops.Ports:
    """`services` — прежний слой с резолвером администратора (сосед финала переезда);
    без него шага нет."""
    if services is None:
        return resolver_ops.Ports(host=Host(), settings=Settings())

    def admin_follow() -> None:
        ensure = getattr(services, "admin_dns_ensure", None)
        if ensure is not None:
            ensure()
    return resolver_ops.Ports(host=Host(), settings=Settings(), admin_follow=admin_follow)
