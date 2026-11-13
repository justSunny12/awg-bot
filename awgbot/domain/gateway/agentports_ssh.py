"""
agentports_ssh.py — порты SSH-доступа шлюза (`agent/gw/ssh`) над прежним слоем.

Общие (база, память процесса на объекте сервисов, фабрика проверок) — из
`agentports_host.py`. Фасады хоста — `infra/sshd`, `infra/nftguard`,
`infra/gwguard` — по имени в момент вызова: тесты подменяют их атрибуты, и
подмена доходит до модуля; исключения фасадов отдаются модулю как есть.
Перевыставление обвязки — метод объекта сервисов, найденный в момент вызова
(тесты подменяют его на экземпляре).
"""
from __future__ import annotations

from awgbot.domain.gateway import agentports_host as hostports


def _sshd():
    from awgbot.infra import sshd
    return sshd


def _nft():
    from awgbot.infra import nftguard
    return nftguard


def _g():
    from awgbot.infra import gwguard
    return gwguard


class Sshd:
    @property
    def Error(self):
        return _sshd().SshdError

    def valid_port(self, port):
        return _sshd().valid_port(port)

    def listening_ports(self):
        return _sshd().listening_ports()

    def effective_ports(self):
        return _sshd().effective_ports()

    def owner(self):
        return _sshd().owner()

    def no_owner(self):
        return _sshd().SshdOwner()

    def omv_firewall_rules(self):
        return _sshd().omv_firewall_rules()

    def port_busy(self, port):
        return _sshd().port_busy(port)

    def set_port(self, port):
        return _sshd().set_port(port)


class Nft:
    def ufw_active(self):
        return _nft().ufw_active()

    def resolve_allow(self, entries):
        return _nft().resolve_allow(entries)

    def classify(self, token):
        return _nft().classify(token)


class Guard:
    @property
    def Error(self):
        return _g().GwGuardError

    def read_env(self):
        return _g().read_env()

    def write_env(self, **fields):
        return _g().write_env(**fields)

    def read_extra(self):
        return _g().read_extra()

    def table_info(self):
        return _g().table_info()

    def set_sync(self, name, desired, info=None):
        return _g().set_sync(name, desired, info)

    def server_host(self):
        return _g().server_host()

    def lan_nets(self):
        return _g().lan_nets()

    def unit_admin_ips(self):
        return _g().unit_admin_ips()

    def collapse(self, entries):
        return _g().collapse(entries)

    def overlaps(self, entry, others):
        return _g().overlaps(entry, others)

    def plumbing_installed(self):
        return _g().plumbing_installed()

    def is_timeout(self, got):
        return _g().is_timeout(got)


def ports(services):
    from awgbot.agent.gw.ssh.ops import Ports
    return Ports(hooks=services, db=hostports.db(services), mem=hostports.Memory(services), kinds=hostports.Kinds(),
                 sshd=Sshd(), nft=Nft(), guard=Guard())
