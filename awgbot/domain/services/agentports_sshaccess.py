"""
agentports_sshaccess.py — модуль порта входа агента над прежним слоем: порты.

sshd хоста — фасад `infra.sshd` над службой хоста; порт зовёт его функции по
имени модуля при каждом вызове, поэтому подмены `infra.sshd.*` в тестах доходят
и до модуля агента. Отказ фасада (`SshdError`) — `Refused` модуля с тем же
текстом. Порт входа в настройках — `app.network.ssh_port` (`common.settings`):
по его записи хук настроек прежнего слоя переставляет таблицу фильтра. Фильтр
входа — фасад `infra.nftguard`, пока модуль файервола не собран в агенте.
"""
from __future__ import annotations

import logging

from awgbot.agent.sshaccess import ops as ssh_ops
from awgbot.agent.sshaccess.model import SshdOwner
from awgbot.common import config, settings
from awgbot.infra import nftguard, sshd
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.services")


class Sshd:
    """sshd хоста — функциями `infra.sshd`."""

    def listening(self) -> list[Port]:
        try:
            return [Port(int(p)) for p in sshd.listening_ports()]
        except sshd.SshdError as e:
            raise ssh_ops.Refused(str(e)) from None

    def owner(self) -> SshdOwner:
        try:
            got = sshd.owner()
        except sshd.SshdError as e:
            raise ssh_ops.Refused(str(e)) from None
        return SshdOwner(kind=got.kind, where=got.where,  # type: ignore[arg-type]
                         port=None if got.port is None else Port(int(got.port)), detail=got.detail,
                         files=list(got.files))

    def port_busy(self, port: Port) -> str:
        try:
            return sshd.port_busy(int(port))
        except sshd.SshdError as e:
            raise ssh_ops.Refused(str(e)) from None

    def port_put(self, port: Port) -> None:
        try:
            lines = sshd.set_port(int(port))
        except sshd.SshdError as e:
            raise ssh_ops.Refused(str(e)) from None
        for line in lines:
            log.info("sshd: %s", line)


class Settings:
    """Порт входа — `common.settings` (горячо: правка руками действует сразу)."""

    def ssh_port(self) -> Port:
        return Port(int(settings.get_int("app.network.ssh_port", config.SSH_PORT)))

    def ssh_port_put(self, port: Port) -> None:
        settings.set_value("app.network.ssh_port", int(port))


class Filter:
    """Фильтр входа — фасадом `infra.nftguard`; резолв имён — тот же, что у
    сверки таблицы (кэш), остального файервола не собираем."""

    def enabled(self) -> bool:
        return bool(nftguard.enabled())

    def allowed(self) -> ssh_ops.Allowed:
        raw = list(settings.get("app.firewall.ssh_allow", []) or [])
        if not raw:
            return ssh_ops.Allowed()
        got = nftguard.ssh_allow(raw)
        return ssh_ops.Allowed(allow=tuple(str(v) for v in raw), allow4=tuple(got["v4"]), allow6=tuple(got["v6"]),
                               unresolved=tuple(got["bad"]))


def ports() -> ssh_ops.Ports:
    return ssh_ops.Ports(sshd=Sshd(), settings=Settings(), filter=Filter())
