"""Стенд модулей хоста шлюза агента (`agent/gw/{host,mon,lan,own,svc}`) с подставными портами.

Фасад обвязки — словарь ответов по имени операции (ответ-исключение бросается,
вызовы помнятся по порядку); база — словарь ключей состояния с той же
семантикой «то же значение не пишется»; память процесса — поля объекта
сервисов стенда; файлы — временный каталог. Шаги (`Hooks`) — объект сервисов
стенда: по умолчанию каждый шаг зовёт модуль, как переходник прежнего слоя;
тест подменяет шаг полем объекта, как тесты прежнего слоя подменяют метод.
События монитора и списков — в настоящую строгую очередь стенда (`events`) с
действиями после доставки сборки шлюза.
"""
from __future__ import annotations

import contextlib
import json
import os
import pathlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator

from awgbot.agent.gw.host.ops import Host
from awgbot.agent.gw.host.ops import Ports as HostPorts
from awgbot.agent.gw.host._ports import Conf
from awgbot.agent.gw.lan.ops import Lan
from awgbot.agent.gw.lan.ops import Ports as LanPorts
from awgbot.agent.gw.mon.ops import Mon
from awgbot.agent.gw.mon.ops import Ports as MonPorts
from awgbot.agent.gw.own.ops import Own
from awgbot.agent.gw.own.ops import Ports as OwnPorts
from awgbot.agent.gw.svc.ops import Ports as SvcPorts
from awgbot.agent.gw.svc.ops import Svc
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent import acks
from awgbot.domain.gateway import agentports_host as legacy
from tests import eventkit

T0 = datetime(2026, 11, 12, 12, 0, 0, tzinfo=STORE_TZ)
ADMIN = 4242


class GuardError(RuntimeError):
    """Исключение подставного фасада (как `GwGuardError`)."""


class FakeGuard:
    """Фасад обвязки: ответ операции — `answers[name]` (значение или вызываемое с
    аргументами; исключение — бросается)."""

    Error = GuardError
    CHAINS = ("input", "forward")

    def __init__(self, root: pathlib.Path) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.root = root
        self.LAN_LISTS_SCRIPT = str(root / "awg-lan-lists.sh")
        self.LAN_FEED_DIR = str(root / "feeds")
        self.OWN_LIST_FILES = ("own-vpn.conf", "own-ru.conf")
        self.DNSMASQ_D = str(root / "dnsmasq.d")
        self.OWN_FILL_TIMEOUT = 600
        self.PEER_SERVICES_CONF = str(root / "peer-svc.conf")
        self.LAN_SERVICES_SCRIPT = str(root / "awg-lan-services.sh")
        self.GW_ETC = str(root / "etc")
        self.answers: dict[str, Any] = {
            "link_state": (True, 5.0, 0, 0), "table_info": None, "lan_table_info": None, "client_subnet": "",
            "iptables_forward_policy": "accept", "forward_accepts": set(), "uplink_interface": "",
            "uplink_policy": {"rule": True, "route": True}, "uplink_policy_ensure": [], "uplink_pubkey": ("", ""),
            "default_route": {"present": False, "dev": "", "via": ""}, "lan_mode": False, "unit_env": "",
            "unit_env_known": "", "unit_state": {"ActiveState": "active", "UnitFileState": "enabled"},
            "script_status": {}, "reassert": (True, ""), "upstream_stats": None, "iface_for_subnet": None,
            "dnsmasq_active": True, "lists_status": {}, "lan_own_lists": (0, 0), "run_lan_domain": (True, ""),
            "run_lan_lists": (True, ""), "run_lan_services": (True, ""), "lan_domain_has_sync": True,
            "avahi_browse": None, "avahi_browse_available": True, "avahi_active": True, "dns_local": None,
            "link_restart": (True, ""),
        }

    def os_error_text(self, e: OSError) -> str:
        return "нет места"

    def __getattr__(self, name: str) -> Any:
        if name not in self.__dict__.get("answers", {}):
            raise AttributeError(name)

        def op(*a: Any, **kw: Any) -> Any:
            self.calls.append((name, *a, *sorted(kw.items())))
            got = self.answers[name]
            if isinstance(got, BaseException):
                raise got
            return got(*a, **kw) if callable(got) else got
        return op

    def called(self, name: str) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == name]


class FakeFacts:
    def __init__(self) -> None:
        self.refused = 0
        self.cpu: tuple[float | None, bool] = (10.0, False)

    def awg_module(self) -> tuple[str, str] | None:
        return ("1.0.0", "ABC")

    def refusals(self) -> int:
        return self.refused

    def read_smart_health(self) -> str | None:
        return "OK"

    def read_soc_temp(self) -> float | None:
        return 50.0

    def read_pi_throttled(self) -> dict[str, Any] | None:
        return None

    def read_cpu(self) -> tuple[float | None, bool]:
        return self.cpu

    def read_ram(self) -> tuple[float, int] | None:
        return (20.0, 512)

    def read_ram_mb(self) -> tuple[int, int] | None:
        return (512, 1024)

    def read_disk(self) -> tuple[float, float] | None:
        return (30.0, 10.0)

    def read_disks(self) -> list[dict[str, Any]]:
        return []

    def read_uptime_seconds(self) -> int | None:
        return 100

    def built_module_tag(self) -> str:
        return ""

    def module_tag(self) -> str:
        return ""


class MemDb:
    def __init__(self) -> None:
        self.state: dict[str, str] = {}
        self.writes: list[str] = []

    def get_state(self, key: str) -> str | None:
        return self.state.get(key)

    def set_state(self, key: str, value: str) -> bool:
        if self.state.get(key) == value:
            return False
        self.state[key] = value
        self.writes.append(key)
        return True

    def get_state_json(self, key: str, default: Any) -> Any:
        try:
            data = json.loads(self.get_state(key) or "null")
        except ValueError:
            data = None
        return data if isinstance(data, type(default)) else json.loads(json.dumps(default))

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        yield


class Settings:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def get_int(self, key: str, default: int) -> int:
        return int(self.values.get(key, default))

    def get_bool(self, key: str, default: bool) -> bool:
        return bool(self.values.get(key, default))


class Times:
    """Помощники времени: пояс хранения, «сейчас» — часы стенда."""

    def __init__(self, stand: "Stand") -> None:
        self._s = stand

    def to_iso(self, dt: datetime) -> str:
        return dt.astimezone(STORE_TZ).isoformat(timespec="seconds")

    def parse_iso(self, s: str) -> datetime:
        return datetime.fromisoformat(s)

    def elapsed(self, since: datetime, until: datetime | None = None) -> float:
        return (until or self._s.now).timestamp() - since.timestamp()

    def iso_dt(self, iso: Any, fallback: str = "") -> str:
        return str(iso or fallback)

    def age_short(self, seconds: Any) -> str:
        return f"{seconds}s"


@dataclass
class Channel:
    online: bool = False
    minus_calls: list[tuple[int, int, int]] = field(default_factory=list)

    def minus(self, slot_id: int, link_rx: int, link_tx: int) -> tuple[int, int]:
        self.minus_calls.append((slot_id, link_rx, link_tx))
        return link_rx, link_tx


class Services:
    """Объект сервисов стенда: память процесса — его поля, шаги — методы, которые
    по умолчанию зовут модули (как переходники прежнего слоя)."""

    TG_RANGES = ("91.108.4.0/22", "149.154.160.0/20")
    GH_RANGES = ("140.82.112.0/20",)
    _guard_info: dict[str, Any] | None = None
    _last_reassert: float = float("-inf")
    _ssh_last_reassert: float = float("-inf")
    _own_run: str = ""

    def __init__(self, stand: "Stand") -> None:
        self._st = stand
        self.channel = Channel()

    def __getattr__(self, name: str) -> Any:
        st = self.__dict__["_st"]
        for mod, attr in ((st.host, name), (st.host, name.lstrip("_")), (st.mon, name), (st.mon, name.lstrip("_")),
                          (st.lan, name), (st.lan, name.lstrip("_")), (st.own, name), (st.svc, name)):
            got = getattr(mod, attr, None)
            if got is not None:
                return got
        raise AttributeError(name)

    # зонд наружу — без сети: замер стенда
    def egress_probe(self) -> float | None:
        return self._st.egress_ms

    # соседи прежнего слоя, которых у модулей нет
    def _rf_note(self, text: str) -> str:
        return text

    def invalidate_ssh_static(self) -> None:
        self._st.calls.append("invalidate_ssh_static")

    def ssh_reconcile(self, info: Any = None) -> list[Any]:
        return []

    def ssh_port_fact(self) -> Any:
        return (22, [22])

    def ssh_checks(self, info: Any, fact: Any = None) -> list[Any]:
        return []

    def ssh_screen(self, info: Any = None, fact: Any = None, conf: bool = True) -> dict[str, Any]:
        return {"port": 22, "owner": "", "filter": False, "allow": [], "sshd_down": False, "new_plumbing": True}

    def cfg_fingerprints(self) -> dict[str, Any]:
        return {"gen": 1}

    def keep_fw_finish(self) -> bool:
        self._st.calls.append("keep_fw_finish")
        return False

    def _streak_alert(self, key: str, bad: bool | None, streak: int, on_text: str, off_text: str,
                      loud: bool = True, critical: bool = True) -> list[Any]:
        return self._st.mon.streak_alert(key, bad, streak, on_text, off_text, loud, critical)

    def _unit_enabled(self) -> bool:
        return self._st.host.unit_enabled()

    def _reassert_throttled(self, why: str) -> bool:
        return self._st.host.reassert_throttled(why)

    def _reassert_due(self) -> bool:
        return self._st.host.reassert_due()

    def _router_masq_stale_now(self) -> bool:
        return self._st.host.router_masq_stale_now()


class Stand:
    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        self.now = T0
        self.calls: list[Any] = []
        self.alerts: list[tuple[Any, ...]] = []
        self.guard = FakeGuard(root)
        self.facts = FakeFacts()
        self.db = MemDb()
        self.settings = Settings()
        self.times = Times(self)
        self.services = Services(self)
        self.claims: list[str] = []
        self.egress_ms: float | None = 12.0
        clock = Clock(now=lambda: self.now)
        s = self.services
        mem = legacy.Memory(s)
        conf = lambda: Conf(link_if="awg0", unit="awg-gw.service", admin_id=ADMIN)   # noqa: E731
        kinds = legacy.Kinds()
        files = legacy.Files()
        self.host = Host(clock=clock, ports=HostPorts(hooks=s, db=self.db, mem=mem, guard=self.guard,
                                                      facts=self.facts, files=files, keys=_Keys(self), kinds=kinds,
                                                      conf=conf))
        self.events = eventkit.queue_at(root / "ev.db")
        self.mon = Mon(clock=clock, ports=MonPorts(hooks=s, db=self.db, mem=mem, guard=self.guard, facts=self.facts,
                                                   kinds=kinds, settings=self.settings, times=self.times,
                                                   alerts=_Alerts(self), evidence=_Evidence(), snap=_Snap(),
                                                   month=_Month(), adapter=_Adapter(), reserve=_NoReserve(),
                                                   conf=conf), events=self.events)
        self.lan = Lan(clock=clock, ports=LanPorts(hooks=s, db=self.db, mem=mem, guard=self.guard, files=files,
                                                   kinds=kinds, times=self.times, conf=conf), events=self.events)
        self.cfg = None                                  # документа конфигурации у стенда хоста нет
        acks.wire(self.events, acks.gateway(self))       # стенд вместо сборки шлюза: монитор у него свой
        self.own = Own(clock=clock, ports=OwnPorts(hooks=s, db=self.db, mem=mem, guard=self.guard, files=files,
                                                   kinds=kinds, times=self.times, run=_Run(s),
                                                   plural=lambda n, one, few, many: one))
        self.svc = Svc(clock=clock, ports=SvcPorts(hooks=s, db=self.db, mem=mem, guard=self.guard, files=files,
                                                   kinds=kinds, times=self.times, dnsmasq=_Dnsmasq()))

    def write(self, path: str, text: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pathlib.Path(path).write_text(text, encoding="utf-8")


class _Keys:
    def __init__(self, st: Stand) -> None:
        self._st = st

    def claim(self, pubkey: str) -> str:
        self._st.claims.append(pubkey)
        return f"claim:{pubkey}"


class _Alerts:
    """Серия прежним уведомлением (линк) — только запись вызова; серии событиями — настоящим
    правилом серий (тем же, что у переходника прежнего слоя)."""

    def __init__(self, st: Stand) -> None:
        self._st = st

    def streak(self, keys: tuple[str, str, str], bad: bool | None, streak: int, on_text: str, off_text: str, *,
               loud: bool, critical: bool, kind_on: str, kind_off: str, variant: str) -> list[Any]:
        self._st.alerts.append((keys[0], bad, kind_on, variant))
        return []

    def advance(self, hi: int, lo: int, bad: bool, armed: bool, streak: int) -> tuple[int, int, str | None]:
        from awgbot.domain.gateway.agentports_mon import Alerts
        return Alerts(None).advance(hi, lo, bad, armed, streak)


class _Probe:
    def verdict(self, rx: int, tx: int, *, minus: Any, probe: Any, every: float, on_traffic: Any,
                back_is_rx: bool) -> tuple[Any, str]:
        minus(rx, tx)
        return probe(), "probe"


class _Evidence:
    def probe(self, threshold: int) -> _Probe:
        return _Probe()


class _Snap:
    def collect(self, **kw: Any) -> dict[str, Any]:
        return dict(kw)


class _Month:
    def account(self, acc: dict[str, Any], rx: int, tx: int, month: str) -> dict[str, Any]:
        return {"month": month, "rx": rx, "tx": tx}


class _Adapter:
    def bot_username(self) -> str:
        return "gw_bot"

    def bot_name(self) -> str:
        return "Шлюз"


class _NoReserve:
    def panel_view(self) -> dict[str, Any]:
        return {}

    def quorum_panel_view(self) -> dict[str, Any]:
        return {}

    def snapshot(self) -> dict[str, Any] | None:
        return None

    def quorum_snapshot(self) -> dict[str, Any] | None:
        return None

    def srv_ep(self) -> str:
        return ""


class _Run:
    def __init__(self, services: Services) -> None:
        self._s = services

    def get(self) -> str:
        return str(self._s._own_run)

    def set(self, run: str) -> None:
        type(self._s)._own_run = run


class _Dnsmasq:
    def render(self, items: list[dict[str, Any]], own_nets: Any, digest: str) -> str:
        return "".join(f"ptr-record={r.get('n', '')}\n" for r in items)
