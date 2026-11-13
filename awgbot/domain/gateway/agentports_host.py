"""
agentports_host.py — порты модулей хоста шлюза (`agent/gw/{host,mon,lan,own,svc}`) над прежним слоем.

Шаги и соседи (`Hooks`) — сам объект сервисов: каждая операция — его метод
того же имени, найденный в момент вызова (тесты и сборки подменяют методы на
экземпляре и на классе, наследники переопределяют), форма вызова — прежняя.
Память процесса — поля объекта сервисов. База — прежняя `services.db`: ключи
и форма значений — те же, что писали миксины, кэш горячих ключей и замок
транзакции — её же. Хост — прежние фасады (`infra/gwguard`, `hostfacts`,
`hostmetrics`, `awglock`) по имени в момент вызова: подмены их атрибутов
доходят до модулей; исключение фасада обвязки отдаётся модулю как есть
(`Guard.Error`). Файлы читает `base.pathlib_read` этого пакета — его
подменяют тесты. Настройки установки читаются при каждом обращении.

`module(services, name)` — модуль для переходника: у сервисов шлюза — из их
сборки агента (один на экземпляр); у примеси на заглушке (сборщик эталонов,
тесты частей) сборки нет — модуль собирается над ней же на один вызов: всё
его состояние и так живёт на объекте сервисов.
"""
from __future__ import annotations

import glob as _glob
import os
from pathlib import Path


def _g():
    from awgbot.infra import gwguard
    return gwguard


class Guard:
    """Фасад обвязки: каждая операция — функция `infra/gwguard` с теми же аргументами."""

    @property
    def Error(self):
        return _g().GwGuardError

    CHAINS = property(lambda self: _g().CHAINS)
    LAN_LISTS_SCRIPT = property(lambda self: _g().LAN_LISTS_SCRIPT)
    LAN_FEED_DIR = property(lambda self: _g().LAN_FEED_DIR)
    OWN_LIST_FILES = property(lambda self: _g().OWN_LIST_FILES)
    DNSMASQ_D = property(lambda self: _g().DNSMASQ_D)
    OWN_FILL_TIMEOUT = property(lambda self: _g().OWN_FILL_TIMEOUT)
    PEER_SERVICES_CONF = property(lambda self: _g().PEER_SERVICES_CONF)
    LAN_SERVICES_SCRIPT = property(lambda self: _g().LAN_SERVICES_SCRIPT)
    GW_ETC = property(lambda self: _g().GW_ETC)

    def link_state(self, *a, **kw):
        return _g().link_state(*a, **kw)

    def link_restart(self, *a, **kw):
        return _g().link_restart(*a, **kw)

    def table_info(self, *a, **kw):
        return _g().table_info(*a, **kw)

    def lan_table_info(self, *a, **kw):
        return _g().lan_table_info(*a, **kw)

    def client_subnet(self, *a, **kw):
        return _g().client_subnet(*a, **kw)

    def iptables_forward_policy(self, *a, **kw):
        return _g().iptables_forward_policy(*a, **kw)

    def forward_accepts(self, *a, **kw):
        return _g().forward_accepts(*a, **kw)

    def uplink_interface(self, *a, **kw):
        return _g().uplink_interface(*a, **kw)

    def uplink_policy(self, *a, **kw):
        return _g().uplink_policy(*a, **kw)

    def uplink_policy_ensure(self, *a, **kw):
        return _g().uplink_policy_ensure(*a, **kw)

    def uplink_pubkey(self, *a, **kw):
        return _g().uplink_pubkey(*a, **kw)

    def default_route(self, *a, **kw):
        return _g().default_route(*a, **kw)

    def lan_mode(self, *a, **kw):
        return _g().lan_mode(*a, **kw)

    def unit_env(self, *a, **kw):
        return _g().unit_env(*a, **kw)

    def unit_env_known(self, *a, **kw):
        return _g().unit_env_known(*a, **kw)

    def unit_state(self, *a, **kw):
        return _g().unit_state(*a, **kw)

    def script_status(self, *a, **kw):
        return _g().script_status(*a, **kw)

    def reassert(self, *a, **kw):
        return _g().reassert(*a, **kw)

    def upstream_stats(self, *a, **kw):
        return _g().upstream_stats(*a, **kw)

    def iface_for_subnet(self, *a, **kw):
        return _g().iface_for_subnet(*a, **kw)

    def dnsmasq_active(self, *a, **kw):
        return _g().dnsmasq_active(*a, **kw)

    def lists_status(self, *a, **kw):
        return _g().lists_status(*a, **kw)

    def lan_own_lists(self, *a, **kw):
        return _g().lan_own_lists(*a, **kw)

    def run_lan_domain(self, *a, **kw):
        return _g().run_lan_domain(*a, **kw)

    def run_lan_lists(self, *a, **kw):
        return _g().run_lan_lists(*a, **kw)

    def run_lan_services(self, *a, **kw):
        return _g().run_lan_services(*a, **kw)

    def lan_domain_has_sync(self, *a, **kw):
        return _g().lan_domain_has_sync(*a, **kw)

    def os_error_text(self, *a, **kw):
        return _g().os_error_text(*a, **kw)

    def avahi_browse(self, *a, **kw):
        return _g().avahi_browse(*a, **kw)

    def avahi_browse_available(self, *a, **kw):
        return _g().avahi_browse_available(*a, **kw)

    def avahi_active(self, *a, **kw):
        return _g().avahi_active(*a, **kw)

    def dns_local(self, *a, **kw):
        return _g().dns_local(*a, **kw)


class Facts:
    """Факты железа и модуля: `hostfacts`, `hostmetrics`, `awglock` — по имени в момент вызова."""

    def awg_module(self):
        from awgbot.infra import hostfacts
        return hostfacts.awg_module()

    def refusals(self):
        from awgbot.infra import hostfacts
        return hostfacts.refusals()

    def built_module_tag(self):
        from awgbot.infra import awglock
        return awglock.built_module_tag()

    def module_tag(self):
        from awgbot.infra import awglock
        return awglock.module_tag()

    def read_smart_health(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_smart_health()

    def read_soc_temp(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_soc_temp()

    def read_pi_throttled(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_pi_throttled()

    def read_cpu(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_cpu()

    def read_ram(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_ram()

    def read_ram_mb(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_ram_mb()

    def read_disk(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_disk()

    def read_disks(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_disks()

    def read_uptime_seconds(self):
        from awgbot.infra import hostmetrics
        return hostmetrics.read_uptime_seconds()


class Files:
    """Файлы хоста. Чтение текста — `base.pathlib_read` (по имени в момент вызова)."""

    def read(self, path):
        from awgbot.domain.gateway import base
        return base.pathlib_read(path)

    def read_bytes(self, path):
        with open(path, "rb") as f:
            return f.read()

    def read_text(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def exists(self, path):
        return os.path.exists(path)

    def isdir(self, path):
        return os.path.isdir(path)

    def glob(self, pattern):
        return _glob.glob(pattern)

    def release(self):
        return os.uname().release

    def makedirs(self, path, mode):
        os.makedirs(path, mode=mode, exist_ok=True)

    def write_atomic(self, path, text):
        from awgbot.util import fsatomic
        fsatomic.write_atomic(path, text)

    def write_private(self, path, text):
        from awgbot.util.fsatomic import write_private
        write_private(Path(path), text)


class Keys:
    def claim(self, pubkey):
        import socket
        from awgbot.common import config
        from awgbot.domain.gateway import base
        from awgbot.runtime.linkclient.common import CAPS
        from awgbot.util import bundlecrypt, gwsign
        priv = bundlecrypt.read_privkey(base.pathlib_read(config.GW_LINK_CONF))
        return gwsign.sign(priv, "claim", pubkey, host=socket.gethostname(), caps=CAPS)


class Kinds:
    """Проверки и снимок — прежние классы `domain/gateway/base`."""

    def check(self, name, ok, detail="", group="", off=False):
        from awgbot.domain.gateway.base import GwCheck
        return GwCheck(name, ok, detail, group=group, off=off)

    def status(self):
        from awgbot.domain.gateway.base import GwStatus
        return GwStatus()

    def status_json(self, raw):
        from awgbot.domain.gateway.base import GwStatus
        return GwStatus.from_json(raw)


class Memory:
    """Память процесса на объекте сервисов."""

    def __init__(self, services) -> None:
        self._s = services

    def get(self, name, default=None):
        return vars(self._s).get(name, default)

    def put(self, name, value):
        vars(self._s)[name] = value

    def pop(self, name, default=None):
        return vars(self._s).pop(name, default)

    def setdefault(self, name, default):
        return vars(self._s).setdefault(name, default)

    def attr(self, name, *default):
        return getattr(self._s, name, *default)

    def set_attr(self, name, value):
        setattr(self._s, name, value)


def db(services):
    """База прежнего слоя — объект `services.db` (у сервисов он один на всё время
    жизни; подмены его методов в тестах — на этом объекте). У примеси на заглушке
    базы может не быть: модулю на такой вызов она не нужна."""
    return getattr(services, "db", None)


def conf():
    from awgbot.agent.gw.host._ports import Conf
    from awgbot.common import config
    return Conf(link_if=config.GW_LINK_IF, unit=config.GW_UNIT, admin_id=config.ADMIN_ID)


def times():
    from awgbot.util import timeutil
    return timeutil


def ports(services):
    from awgbot.agent.gw.host.ops import Ports
    return Ports(hooks=services, db=db(services), mem=Memory(services), guard=Guard(), facts=Facts(),
                 files=Files(), keys=Keys(), kinds=Kinds(), conf=conf)


def _clock():
    """Часы модуля на заглушке — как у сборки агента шлюза: `timeutil.now` при каждом обращении."""
    from awgbot.agent.kernel.clock import Clock
    from awgbot.util import timeutil
    return Clock(now=lambda: timeutil.now())


def module(services, name: str):
    """Модуль `name` (host, mon, lan, own, svc, ssh) для переходника прежнего миксина."""
    if hasattr(type(services), "agent"):
        return getattr(services.agent, name)
    from awgbot.agent.gw.host.ops import Host
    from awgbot.agent.gw.lan.ops import Lan
    from awgbot.agent.gw.mon.ops import Mon
    from awgbot.agent.gw.own.ops import Own
    from awgbot.agent.gw.ssh.ops import Ssh
    from awgbot.agent.gw.svc.ops import Svc
    from awgbot.domain.gateway import agentports_lan, agentports_mon, agentports_own, agentports_ssh, agentports_svc
    cls, build = {"host": (Host, ports), "mon": (Mon, agentports_mon.ports), "lan": (Lan, agentports_lan.ports),
                  "own": (Own, agentports_own.ports), "svc": (Svc, agentports_svc.ports),
                  "ssh": (Ssh, agentports_ssh.ports)}[name]
    return cls(clock=_clock(), ports=build(services))
