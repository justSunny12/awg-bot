"""Как тесты поднимают модуль `routing` — все догадки о том, чего договор не называет, в одном месте.

Таблицы модуля ссылаются на профили и устройства (`routing_grant.profile_id → clients`, `routing_device.device_id →
devices`, `routing_domain.profile_id → clients`), поэтому стенд — настоящая область «люди» снизу (`access`,
`identity`, `users`, `devices` — их сборками, `tests5/people/users/_make.py::People`) и `routing` над той же базой.
Профили и устройства заводятся операциями договоров людей; прочие соседи — подставные по `Protocol`.

Что взято из договора: `routing/api.py` — 26 операций, порты у себя `Nat` (firewall) и `Provisioning` (backups), исполнения
портов нижних в `routing/serves.py` (`slots.Traffic`, `slots.Policy`, `users.Dependents`, `devices.Lifecycle`,
`traffic.Links`); нужды от нижних модулей: `health.boot`, `users`, `devices`, `slots.list/get/base_link/base_link_put/
link_state/feeds/feeds_put`, `resolver.users().listen`, `peers.ifaces/live_addrs`, `configs.server_host`, `notify.mail.box`;
сторона хоста — `route.*` и `job.wait`; такты `routing.liveness`, `routing.sync`, `routing.lists`, `routing.feeds`,
шаг старта `routing.cold_start`; списки и фиды качаются из процесса агента.

Догадки (на стыке правится только этот файл):
- `routing/build.py::build(base, *, users, devices, health, slots, resolver, peers, configs, mail, host, nat,
  provisioning, net, sleep)` (докстрока сборки); места портов `nat` и `provisioning` — `Bind`; `sleep` — пауза диагностики, у стенда — без
  ожидания по часам (`World.naps`, `World.on_nap`);
- сторона хоста — `routing._host.core.Core(host_client)`;
- сеть наружу — порт сети модуля (аргумент сборки `net`, протокол `routing/_net.py::Net`): `fetch(url) -> (тело
  | None, текст ошибки, код HTTP; 0 — ответа не было)`; `ask(server, domain, timeout) -> bool` — досев: A-запрос к
  своему резолверу `server`, в ответе есть адреса; срок досева модуль отдаёт аргументом;
- `routing/serves.py`: `Lifecycle(routing_api)`, `Dependents(routing_api)`, `Traffic(routing_api)`,
  `Policy(routing_api)`, `Links(routing_api)` — конструкторы берут исполнителя `Api` модуля;
- метка зонда слота — бит `1 << slot` (как у службы хоста: `core.route.model`, шапка `Slot`), метка доступа —
  настройка `app.routing.fwmark`; подставная служба хоста отвечает на зонд по тому, какой слот назван меткой.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from awgbot.agent.configs import api as configs_api
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Boot
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Built
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface, LinkLive
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Dns, Users
from awgbot.agent.routing import needs as routing_needs
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import FeedsHeld, LinkState, Slot
from awgbot.core.fw.model import AcctImage
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from awgbot.core.route.model import Facts, Members, PolicyResult, PolicyState, Probe, Provisioned, SetSize, SetState, \
    SlotState, State, SubnetRoute
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Bytes, Moment
from tests5.kit import FakeHost, fake, kernel_db, module_def
from tests5.kit.clock import T0
from tests5.people.devices._make import MAIN, PREFIX, Window, Wires
from tests5.people.users._make import STACK, People

SUBNET = f"{PREFIX[MAIN]}.0/24"                      # подсеть пользователей основного интерфейса (адреса `Wires`)
FWMARK = 1
JOB = "00112233aabbccdd"
LIST_A = "https://lists.example.org/a.lst"
LIST_B = "https://lists.example.org/b.lst"


def slot(id_: int, *, device: int = 900, usable: bool = True, lan_mode: bool = False,
         replacing: bool = False, link: str | None = None, created_at: str = T0.isoformat()) -> Slot:
    return Slot(id=id_, device=device, name=f"gw{id_}", label="", link=link or f"awg-gw{id_}",
                lan_mode=lan_mode, lan_subnets=[], replacing=replacing, usable=usable, created_at=created_at)


# ── служба хоста за `route.*` ────────────────────────────────────────────────

ADMIN_ADDR = "10.255.53.53"                         # проверенный адрес резолвера администратора (`admin_addr`)

class RouteHost:
    """Транзит со слов ядра: наборы, правила, рубильник, списки резолвера, политика слотов, зонды."""

    def __init__(self) -> None:
        self.host = FakeHost()
        self.src: dict[str, tuple[str, ...]] = {}
        self.dst: set[str] = set()
        self.rules: tuple[Any, ...] = ()
        self.hooks: tuple[str, ...] = ()
        self.domains: dict[str, tuple[str, ...]] = {}
        self.route: str | None = None
        self.slot_routes: dict[int, str] = {}
        self.alive: set[int] = set()                    # слоты, через которые зонд проходит
        self.shaking: set[int] = set()                  # слоты, чей линк жив (рукопожатие), а наружу не проходит
        self.active_slot: int | None = None             # куда ведёт маршрут таблицы доступа (метка доступа)
        self.links: dict[str, int] = {}                 # линк → слот (для метки доступа)
        self.fail: dict[str, HostRefusal] = {}
        self.provision_end: tuple[str, str | None, str | None] = ("ok", None, None)   # end, why, step
        self.provision_warns: tuple[str, ...] = ()        # предупреждения прошедших шагов (`Provisioned.warns`)
        self.acct: AcctImage | None = None              # таблица учёта трафика через шлюзы (`fw.acct_get`)
        self.rule = False                               # правило «метка → таблица» стоит (ставит `rule_put`)
        self.active_missed: tuple[Any, ...] = ()        # части `active_put`, которые не встали (ответ `missed`)
        self.clamps: set[str] = set()                   # линки с подрезкой MSS (ставит `clamp_add`)
        self.dst_count: dict[str, int] = {}             # набор назначений → сколько адресов выучил резолвер
        self.ms = 20                                    # задержка прошедшего зонда
        self.journal: list[tuple[str, dict[str, Any]]] = []
        self.host_params: Any = None                    # принятые значения обвязки (`route.host_put`)
        self.running: list[str] = []                    # виды заданий, которые идут (`job.running`)
        for op, fn in {
            "route.dst_ensure": self._dst_ensure, "route.src_put": self._src_put, "route.set_del": self._set_del,
            "route.rules_put": self._rules_put, "route.hooks_put": self._hooks_put,
            "route.clamp_add": self._clamp_add, "route.domains_put": self._domains_put,
            "route.rule_put": self._rule_put,
            "route.active_put": self._active_put, "route.slot_put": self._slot_put,
            "route.slot_drop": self._slot_drop,
            "route.probe": self._probe, "route.facts": self._facts, "route.policy_state": self._policy,
            "route.state": self._state, "route.members": self._members, "route.sizes": self._sizes,
            "route.host_put": self._host_put, "route.provision": lambda keepalive: Started(job=JOB), "route.provision_result": self._provisioned,
            "job.wait": self._wait, "fw.acct_get": lambda: self.acct,
            "job.running": lambda: tuple(Job(id=JOB, kind=k, ran=None) for k in self.running),  # type: ignore[arg-type]
        }.items():
            self.host.answer_with(op, self._logged(op, fn))

    def _logged(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.journal.append((op, dict(args)))
            refusal = self.fail.get(op)
            if refusal is not None:
                raise HostRefused(refusal)
            return fn(**args)
        return run

    def refuse(self, op: str, code: str = "failed", why: str = "exit") -> None:
        self.fail[op] = HostRefusal(op=op, code=code, why=why, detail="DUMMY")           # type: ignore[arg-type]

    def allow(self, op: str) -> None:
        self.fail.pop(op, None)

    # ── правки ───────────────────────────────────────────────────────────────
    def _dst_ensure(self, name: str) -> bool:
        had = name in self.dst
        self.dst.add(name)
        return not had

    def _src_put(self, name: str, addrs: tuple[str, ...]) -> bool:
        changed = self.src.get(name) != tuple(addrs)
        self.src[name] = tuple(addrs)
        return changed

    def _set_del(self, name: str) -> bool:
        if any(name in (r.src, r.dst) for r in self.rules):     # на набор ссылается правило — `invalid`
            raise HostRefused(HostRefusal(op="route.set_del", code="invalid", why="unknown", detail=""))
        had = name in self.src or name in self.dst
        self.src.pop(name, None)
        self.dst.discard(name)
        return had

    def _rules_put(self, rules: tuple[Any, ...], mark: int) -> bool:
        for r in rules:                                 # правило на набор, которого нет, — `invalid` (договор)
            if r.src not in self.src or r.dst not in self.dst:
                raise HostRefused(HostRefusal(op="route.rules_put", code="invalid", why="unknown", detail=""))
        changed = self.rules != tuple(rules)
        self.rules = tuple(rules)
        return changed

    def _hooks_put(self, subnets: tuple[str, ...]) -> bool:
        changed = self.hooks != tuple(subnets)
        self.hooks = tuple(subnets)
        return changed

    def _clamp_add(self, link: str) -> bool:
        had = link in self.clamps
        self.clamps.add(link)
        return not had

    def _host_put(self, params: Any) -> bool:
        changed, self.host_params = self.host_params != params, params
        return changed

    def _rule_put(self, table: int, mark: int) -> PolicyResult:
        changed, self.rule = not self.rule, True
        return PolicyResult(changed=changed, missed=())

    def _domains_put(self, lists: tuple[Any, ...]) -> bool:
        new = {d.name: tuple(d.domains) for d in lists}
        changed = new != self.domains
        self.domains = new
        return changed

    def _active_put(self, table: int, link: str) -> PolicyResult:
        changed = self.route != link
        self.route = link
        self.active_slot = self.links.get(link)
        return PolicyResult(changed=changed, missed=self.active_missed)

    def _slot_put(self, table: int, slot: int, link: str, via: str | None) -> PolicyResult:
        self.slot_routes[slot] = link
        self.links[link] = slot
        return PolicyResult(changed=True, missed=())

    def _slot_drop(self, table: int, slot: int) -> PolicyResult:
        self.slot_routes.pop(slot, None)
        return PolicyResult(changed=True, missed=())

    # ── чтения ───────────────────────────────────────────────────────────────
    def _probe(self, targets: tuple[Any, ...], timeout: int, mark: int) -> Probe:
        if mark == FWMARK:
            ok = self.active_slot in self.alive
        else:
            ok = any(mark == 1 << s and s in self.alive for s in range(1, 31))
        return Probe(ok=ok, ms=self.ms if ok else None)

    def _facts(self, link: str | None, subnets: tuple[str, ...]) -> Facts:
        return Facts(ip=True, dnsmasq=True, dnsmasq_version="2.90", nftset=True, resolver_unit=True,
                     link=None if link is None else True,
                     subnets=tuple(SubnetRoute(present=True, dev=MAIN, via=None, text="") for _ in subnets))

    def _policy(self) -> PolicyState:
        return PolicyState(rule=self.rule, route=self.route,
                           slots=tuple(SlotState(slot=s, rule=True, route=link) for s, link in self.slot_routes.items()))

    def _state(self) -> State:
        sets = tuple(SetState(name=n, learned=False) for n in self.src) + \
            tuple(SetState(name=n, learned=True) for n in sorted(self.dst))
        return State(table=True, sets=sets, rules=len(self.rules), hooks=self.hooks, clamps=tuple(sorted(self.clamps)))

    def _sizes(self, names: tuple[str, ...]) -> tuple[SetSize, ...]:
        return tuple(SetSize(name=n, count=len(self.src[n]) if n in self.src else self.dst_count.get(n, 0))
                     for n in names if n in self.src or n in self.dst)

    def _members(self, names: tuple[str, ...]) -> tuple[Members, ...]:
        return tuple(Members(name=n, addrs=self.src[n]) for n in names if n in self.src)

    def _wait(self, id: str, seconds: int) -> Job:
        end, why, _ = self.provision_end
        return Job(id=id, kind="routeprov", ran=Ran(end=end, how="done" if end == "ok" else None, why=why))  # type: ignore[arg-type]

    def _provisioned(self, job: str) -> Provisioned:
        end, why, step = self.provision_end
        warns = self.provision_warns
        return Provisioned(step=step, ran=Ran(end=end, how="done" if end == "ok" else None, why=why,  # type: ignore[arg-type]
                                              warns=warns if end == "ok" else ()), warns=warns)  # type: ignore[arg-type]

    # ── глазами теста ────────────────────────────────────────────────────────
    def ops(self, prefix: str = "") -> list[str]:
        return [op for op, _ in self.journal if op.startswith(prefix)]

    def addresses(self) -> set[str]:
        """Адреса устройств, чей трафик размечается: все наборы устройств."""
        return {a for addrs in self.src.values() for a in addrs}


class Web:
    """Сеть наружу за портом модуля (`routing/_net.py::Net`): `pages` — адрес → (код HTTP, текст); нет адреса или
    он в `down` — ответа не было (код 0 и текст ошибки); код не 200 — тела нет; `dns` — имя → адреса у своего
    резолвера (досев: в ответе есть адреса)."""

    def __init__(self) -> None:
        self.pages: dict[str, tuple[int, str]] = {}
        self.down: set[str] = set()
        self.fetched: list[str] = []
        self.dns: dict[str, list[str]] = {}
        self.asked: list[tuple[str, str]] = []
        self.timeouts: list[float] = []

    def fetch(self, url: str) -> tuple[str | None, str, int]:
        self.fetched.append(url)
        if url in self.down or url not in self.pages:
            return None, "DUMMY: connection refused", 0
        code, text = self.pages[url]
        if code != 200:
            return None, f"DUMMY: HTTP {code}", code
        return text, "", code

    def ask(self, server: str, domain: str, timeout: float) -> bool:
        self.asked.append((server, domain))
        self.timeouts.append(float(timeout))
        return bool(self.dns.get(domain))

    def tries(self, url: str) -> int:
        return self.fetched.count(url)


# ── порты, которые исполняет routing, — до сборки модуля ─────────────────────

class LateLifecycle:
    """Место исполнения `devices.Lifecycle` модуля routing в перечне устройств: модуль собирается после людей."""

    def __init__(self) -> None:
        self.target: Any = None

    def device_born(self, device: Any, profile: Any) -> None:
        self.target.device_born(device, profile)

    def device_moved(self, device: Any, donor: Any, why: Any) -> None:
        self.target.device_moved(device, donor, why)

    def device_leaving(self, device: Any, archive: bool) -> None:
        self.target.device_leaving(device, archive)

    def slot_left(self, device: Any) -> None:
        self.target.slot_left(device)


class LateDependents:
    def __init__(self) -> None:
        self.target: Any = None

    def profile_leaving(self, profile: Any, why: Any, heir: Any) -> None:
        self.target.profile_leaving(profile, why, heir)


# ── стенд ────────────────────────────────────────────────────────────────────

class World(People):
    """Люди (до `devices`) и routing над одной базой. `w.rt` — исполнитель routing; `w.route` — служба хоста;
    `w.web` — сеть; `w.slot_list` — слоты, которые отдаёт `slots.list()`; `w.base_link` — линк обвязки."""

    NAMES = STACK[:STACK.index("devices") + 1]

    def __init__(self, tmp_path: str | Path, *, settings: dict[str, object] | None = None,
                 slots: Iterable[Slot] = (), base_link: str | None = "awg-gw", boot: str = "boot-1",
                 role: str = "server") -> None:
        self.names = self.NAMES
        self.role = role
        from tests5.kit import FakeClock
        self.clock = FakeClock()
        self.kernel = kernel_db(Path(tmp_path) / "agent.db",
                                tuple(module_def(m) for m in self.names) + (module_def("routing"),))
        self._actor: list[str | None] = [None]
        self.layers = {}
        self._settings = dict(settings or {})
        self.binds = {}
        self.life, self.deps = LateLifecycle(), LateDependents()
        self.extra_dependents = (self.deps,)
        self.extra_lifecycle = (self.life,)
        self.wires, self.window = Wires(), Window()
        self.ports = {"wires": self.wires, "window": self.window}
        self._build()
        self.route = RouteHost()
        self.web = Web()
        self.slot_list: list[Slot] = list(slots)
        self.base_link = base_link
        self.boot_id = boot
        self.feeds_held = FeedsHeld(hash="", at=None, checked_at=None)
        self.link_shake: int | None = 0
        self.naps: list[float] = []
        self.on_nap: Callable[[], None] | None = None
        self._neighbours()
        self._build_routing()

    # ── соседи ───────────────────────────────────────────────────────────────
    def _neighbours(self) -> None:
        self.health = fake(health_api.Api)
        self.health.answer_with("boot", lambda: Boot(id=self.boot_id, at=T0.isoformat()))
        self.slots = fake(slots_api.Api)
        self.slots.answer_with("list", lambda: list(self.slot_list))
        self.slots.answer_with("get", self._slot)
        self.slots.answer_with("base_link", lambda: self.base_link)
        self.slots.answer_with("link_state", self._link_state)
        self.slots.answer_with("feeds", lambda: self.feeds_held)
        self.slots.answer("feeds_put", True)
        self.slots.answer("base_link_put", None)
        self.resolver = fake(resolver_api.Api)
        self.resolver.answer("users", Users(dns1="192.0.2.1", dns2=None, own="192.0.2.1", mode="private",
                                            decision="none", installed=True, listen=["192.0.2.1"], active=True))
        self.dns = Dns(dns1="192.0.2.1", dns2=None)     # что отвечает `resolver.dns_for()`
        self.resolver.answer_with("dns_for", lambda iface: self.dns)
        self.admin_addr = ADMIN_ADDR                    # что отвечает `resolver.admin_addr()`
        self.resolver.answer_with("admin_addr", lambda: self.admin_addr)
        self.peers = fake(peers_api.Api)
        self.ifaces = [Iface(name=MAIN, role="main", subnet=SUBNET, port=51820, declared=None)]
        self.peers.answer_with("ifaces", lambda: list(self.ifaces))
        self.former: list[Iface] = []                   # прежний основной после финала переезда (`peers.former`)
        self.peers.answer_with("former", lambda: list(self.former))
        self.peers.answer("live_addrs", [])
        self.peers.answer_with("link_live", self._link_live)
        self.configs = fake(configs_api.Api)
        self.configs.answer("server_host", "vpn.example.org")
        self.keepalive = "25-35"
        self.configs.answer_with("keepalive", lambda: self.keepalive)
        self.mail = fake(mail_api.Api)
        self.mail.answer("box", None)
        self.nat = fake(routing_needs.Nat)
        self.nat.answer("covers", True)
        self.provisioning = fake(routing_needs.Provisioning)
        self.provisioning.answer("pending", False)

    def _link_state(self, slot: int) -> LinkState:
        """Линк слота, через который зонд проходит (или чей линк жив — `route.shaking`), — рукопожатие сейчас;
        молчащий — рукопожатия нет (модуль судит свежестью рукопожатия между зондами)."""
        alive = int(slot) in self.route.alive | self.route.shaking
        return LinkState(handshake=Moment(self.clock.now().isoformat()) if alive else None, rx=Bytes(0), tx=Bytes(0),
                         channel_rx=Bytes(0), channel_tx=Bytes(0))

    def _link_live(self, iface: str) -> LinkLive:
        """Линк с одним пиром (линк обвязки): рукопожатие `link_shake` секунд назад (`None` — его
        не было)."""
        age = self.link_shake
        at = None if age is None else (self.clock.now() - timedelta(seconds=age)).isoformat()
        return LinkLive(handshake=at, rx=0, tx=0, endpoint=None)

    def _nap(self, seconds: float) -> None:
        """Пауза модуля (диагностика между чтениями учёта) — без ожидания по часам: часы стенда и `on_nap`."""
        self.naps.append(float(seconds))
        self.clock.shift(seconds=seconds)
        if self.on_nap is not None:
            self.on_nap()

    def _slot(self, slot: int) -> Slot:
        for s in self.slot_list:
            if s.id == slot:
                return s
        from awgbot.proto.errors import ApiError
        raise ApiError("failed", {"why": "no_slot"})

    def _build_routing(self) -> None:
        from awgbot.agent.routing import build as routing_build
        from awgbot.agent.routing import serves as routing_serves
        from awgbot.agent.routing._host import core as routing_host
        made = routing_build.build(self.base("routing"), users=self.users, devices=self.devices, health=self.health,
                                   slots=self.slots, resolver=self.resolver, peers=self.peers, configs=self.configs,
                                   mail=self.mail, host=routing_host.Core(self.route.host),
                                   nat=self._place("routing.nat", self.nat),
                                   provisioning=self._place("routing.provisioning", self.provisioning), net=self.web,
                                   sleep=self._nap)
        own: Built[Any] = made[0] if isinstance(made, tuple) else made
        assert own.name == "routing", f"сборка отдала {own.name!r}"
        self._put("routing", own)
        self.life.target = routing_serves.Lifecycle(own.api)
        self.deps.target = routing_serves.Dependents(own.api)

    def restart(self) -> None:
        """Процесс агента перезапустился: модуль собран заново над той же базой и тем же хостом — память процесса
        пуста, такты зарегистрированы заново."""
        sched = self.layers["routing"].sched
        sched.jobs.clear()
        sched.pending.clear()
        self._build_routing()

    def _place(self, name: str, impl: Any) -> Any:
        place = self.bind(name)
        place.put(impl)
        return place

    # ── чтения теста ─────────────────────────────────────────────────────────
    @property
    def rt(self) -> Any:
        return self.api("routing")

    @property
    def built(self) -> Built[Any]:
        return self.layers["routing"].built

    def serves(self, name: str) -> Any:
        from awgbot.agent.routing import serves as routing_serves
        return getattr(routing_serves, name)(self.rt)

    def tick(self, name: str) -> Any:
        prev = self._actor[0]
        self._actor[0] = None
        try:
            return self.sched("routing").tick(name)
        finally:
            self._actor[0] = prev

    def run_start(self) -> tuple[str, ...]:
        return self.start("routing")

    def job(self, name: str) -> Any:
        found = [j for j in self.built.jobs if j.name == name]
        assert found, f"такта {name} нет (есть {[j.name for j in self.built.jobs]})"
        return found[0]

    # ── люди операциями договора ─────────────────────────────────────────────
    def dev(self, profile: Any, name: str = "Phone", *, as_: Any = None) -> Any:
        """Устройство профиля, заведённое из чата от имени `as_` (по умолчанию — без актора)."""
        with self.as_(as_):
            return self.devices.add(profile, name).id

    def hand(self, device: Any, owner_tg: int, to_tg: int, label: str = "") -> Any:
        with self.as_(owner_tg):
            code = self.devices.handover(device).code
        with self.as_(to_tg):
            return self.identity.claim(code, label, "")

    def address(self, device: Any) -> str:
        return str(self.devices.get(device).address)

    def allow(self, *profiles: Any) -> Any:
        with self.as_(1):
            return self.rt.grants_put(list(profiles), True)


def two(make, *, alive=(1, 2), **kw) -> World:
    """Два пригодных слота, оба живы; трафик несёт первый (выбран холодным стартом, первый по номеру)."""
    w = make(settings={**ON, **kw.pop("settings", {})}, slots=[slot(1), slot(2)], **kw)
    w.route.alive = set(alive)
    w.admin(1)
    w.run_start()
    for _ in range(4):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    return w


def seen(w: World, kind: str) -> list:
    return w.events("routing").of(kind)


def refusal(op: str, code: str = "failed", why: str = "exit") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail="DUMMY"))            # type: ignore[arg-type]


def ref(id_: Any, name: str) -> dict[str, object]:
    return {"id": int(id_), "name": name}


ON = {"app.routing.enabled": True}

__all__ = ["FWMARK", "JOB", "LIST_A", "LIST_B", "ON", "RouteHost", "SUBNET", "Web", "World", "ref", "refusal", "seen",
           "slot", "two"]
