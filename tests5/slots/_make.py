"""Общий стенд области «слоты и канал шлюза» (сервер) и все догадки о сборке модуля slots — в одном месте.

Стенд — модуль `slots` над настоящими нижними области людей (`access`, `identity`, `users`, `devices` — строка
слота ссылается на запись устройства: `gateways.device_id → devices`, без каскада, а уход записи доходит до
слотов портом `devices.Lifecycle`), подставной службой хоста (`FakeHost` по договорам `awgbot/core/{link,route,
update}`), подставными нижними вне области людей (`peers`, `health`, `notify.mail`, `channels.telegram`,
`resolver`, `configs` — `fake` по их договорам с ответами по умолчанию), записывающими портами верхних
(`Traffic`, `Policy`, `Filter`, `Releases`, `Sections`, `Rider` трёх семейств и, по слову теста, поставщики
чужой формы `ForeignHello`, `ForeignUpdate` с исполнителем `Rider` семейства `u42`) и подставным шлюзом `Gw` (`_gw.py`) —
вторым концом канала, чьи слова собирает и разбирает настоящий провод (`agent/wire/envelope`, `gwchan/kinds`,
`gwchan/snapshot`, `gwchan/doc`, `wire/sas`).

Что из договора (`agent/slots/api.py`, `model/**`; соседи — `devices/api.py`, `devices/build.py`,
`configs/build.py`; служба хоста — `core/link/api.py`, `core/route/api.py`, `core/update/api.py`):
- исполнения портов нижних — `slots/serves.py`: `Lifecycle(slots_api)`, `Reserved(slots_api)`, `Lan(slots_api)`
  (так их ставят докстроки `devices/build.py` и `configs/build.py`);
- нужды от нижних — `slots.md` II.5.1; порты к верхним и их исполнители — II.5.2; поставщики чужой формы — один
  или ни одного (II.13);
- состав строки `gateways` и вид ключа «чужая линия» `gwlink_line_N = {version, line, need, gateway, since,
  told}` — вход программы переноса 4.2.x (`slots.md` II.6, часть `schema.md`): стенд кладёт их так же, как
  программа переноса (`transfer_slot`), — это законный вход модуля, а не обход договора;
- ключ канала — `envelope.channel_key` от закрытого ключа шлюзовой стороны линка, который слоты читают
  операцией службы хоста `link.slot_side` (её ответ на стенде — `Gw.side_conf`);
- линк первого слота — настройка `app.routing.gw_interface` (`model.GW_INTERFACE`); снятие слота: первого — линк
  на новые ключи (`link.slot_reset`), прочих — снят (`link.slot_rollback`) — докстроки `core/link/api.py`.

Догадки (правятся здесь на стыке):
- `slots/build.py::build(base, *, host, secrets, identity, mail, telegram, health, users, devices, peers, resolver,
  configs, traffic, policy, filter, releases, sections, riders, foreign_hello, foreign_update)`; сторона хоста —
  `slots/_host/core.py::Core(client)`; секреты `GW_BOT_TOKEN_<N>` — `kernel.secretfile.EnvFile` над файлом стенда;
  места портов — `Bind` (`riders` — `Bind[tuple[Rider, ...]]`, как `devices.lifecycle`; `foreign_hello`,
  `foreign_update` — `Bind`, НЕ поставленный, когда поставщика нет: сборка сверяет `.bound`);
- слушатель канала (`slots.channel`, S8) открывает сокет сам: способа подать ему соединение стенд пока не
  даёт — `Gw` готовит и разбирает строки, транспорт допишет автор S8 (место — `Gw.transport`);
- имена линков: слот 1 — `awglink`, слот N ≥ 2 — `awglinkN` (как 4.2.0; правило имён — S2 `link/names.py`);
- строка слота без ключа «чужая линия» (`usable_slot`) — заменитель слота, заведённого сопряжением, пока
  сценария сопряжения на стенде нет (S6 заменит его настоящим сопряжением через `Gw`);
- шаги старта модулей стенд исполняет при сборке, как настоящая сборка (`kernel.starts.run`); журнал `trail`
  после сборки чист.

Что даёт авторам S2…S8 (дописывать здесь, а не в своих тестах):
- `w.trail` — один журнал портов верхних и службы хоста по порядку (`("port", "traffic.release", {...})`,
  `("core", "link.slot_reset", {...})`): порядок «трафик увели → линк снят → строка ушла» виден одним списком;
- `w.up` — ответы портов верхних (`w.up.set("traffic.active", 2)`, `w.up.fail("traffic.release", ApiError(...))`);
- `w.low` — факты нижних (`w.low.heads`, `w.low.live`, `w.low.boot`, `w.low.own_host`, `w.low.adapter`);
- `w.host_refuse(op, …)`, `w.host_answer(op, value)` — исход операции службы хоста посреди теста;
- `w.gws[N]` — подставной шлюз слота: `hello()`, `hello_other(line, agent)`, `hello_42()`, `word(kind, body)`,
  `snap(**fields)`, `take(line)`, сопряжение — `join_hello(join_id)`, `sas_code(srv_eph, slot)`;
- `w.transfer_slot(...)`, `w.usable_slot(...)`, `w.admin_device()`, `w.token_put(n, token)`.
"""
from __future__ import annotations

import contextlib
import ipaddress
import json
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.configs import api as configs_api
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Boot
from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Head, Iface, Live
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Admin
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.core.link.model import Conf, SlotPing
from awgbot.core.model import Ran
from awgbot.core.update.model import UpdateState
from awgbot.proto.release import VERSION
from awgbot.proto.types import Addr4, IfAddr4, IfName, Moment, Net4, Port
from tests5.kit import FakeClock, FakeHost, fake, kernel_db, module_def
from tests5.kit.clock import T0
from tests5.people.devices._make import Window, Wires
from tests5.people.users._make import People

from ._gw import SERVER_HOST, Gw, key, sides

AREA = ("access", "identity", "users", "devices", "slots")
SERVER_NAME = "srv-one"
TOKEN = "1234567890:DUMMYdummyDUMMYdummyDUMMYdummyDUM"   # токен бота шлюза формы Telegram (заглушка)
TOKEN_2 = "1234567891:DUMMYdummyDUMMYdummyDUMMYdummyDUM"
FIRST_LINK = "awglink"
DEFAULTS: dict[str, object] = {"app.routing.gw_interface": FIRST_LINK}   # слоты развёрнуты


def moment(at: Any) -> Moment:
    return Moment(at.isoformat(timespec="seconds"))


def link_name(n: int) -> str:
    """Догадка: имя линка слота `n` (слот 1 — `awglink`, иначе `awglinkN`)."""
    return FIRST_LINK if n == 1 else f"{FIRST_LINK}{n}"


def link_of(n: int) -> tuple[str, int, str]:
    """Имя, порт и подсеть линка слота `n` по умолчаниям настроек (`LINK_PORTS`, `LINK_CIDRS`)."""
    ports = list(m.LINK_PORTS.default)
    cidrs = list(m.LINK_CIDRS.default)
    port = ports[n - 1] if n <= len(ports) else 20000 + n
    cidr = cidrs[n - 1] if n <= len(cidrs) else f"10.99.99.{4 * (n - 1)}/30"
    return link_name(n), int(port), str(cidr)


def transfer_line(version: str | None = "4.2.0", *, since: Moment | None = None, told: bool = False,
                  line: str | None = None, need: str = VERSION, gateway: bool = True) -> dict[str, object]:
    """Значение ключа «чужая линия» так, как его кладёт программа переноса (`told = false`, `line` пусто)."""
    return {"version": version, "line": line, "need": need, "gateway": gateway,
            "since": since or moment(T0), "told": told}


# ── общий журнал ─────────────────────────────────────────────────────────────

class Trail:
    """Вызовы портов верхних и службы хоста по порядку: `(кто, имя, аргументы)`; кто — `port` или `core`."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def add(self, who: str, name: str, args: Mapping[str, Any]) -> None:
        self.calls.append((who, name, dict(args)))

    def names(self, who: str | None = None) -> list[str]:
        return [n for w, n, _ in self.calls if who is None or w == who]

    def of(self, name: str) -> list[dict[str, Any]]:
        return [a for _, n, a in self.calls if n == name]

    def index(self, name: str) -> int:
        """Номер первого вызова `name` в журнале; не было — `AssertionError`."""
        for i, (_, n, _) in enumerate(self.calls):
            if n == name:
                return i
        raise AssertionError(f"{name} не звался; журнал: {self.names()}")

    def clear(self) -> None:
        self.calls.clear()


# ── порты к верхним ──────────────────────────────────────────────────────────

class RiderStub:
    """Исполнитель `slots.Rider` одного семейства: записывает вызовы, отвечает заданными словами."""

    def __init__(self, family: str, trail: Trail) -> None:
        self.family = family
        self._trail = trail
        self.replies: dict[str, list[tuple[str, dict[str, Any]]]] = {"opened": [], "word": []}

    def opened(self, slot: int, version: str) -> list[tuple[str, dict[str, Any]]]:
        self._trail.add("port", f"rider.{self.family}.opened", {"slot": slot, "version": version})
        return list(self.replies["opened"])

    def word(self, slot: int, msg: kinds.Message) -> list[tuple[str, dict[str, Any]]]:
        self._trail.add("port", f"rider.{self.family}.word", {"slot": slot, "msg": msg})
        return list(self.replies["word"])

    def snapshot(self, slot: int, snap: Snapshot) -> None:
        self._trail.add("port", f"rider.{self.family}.snapshot", {"slot": slot, "snap": snap})

    def closed(self, slot: int) -> None:
        self._trail.add("port", f"rider.{self.family}.closed", {"slot": slot})


class Upper:
    """Записывающие исполнения портов слотов к верхним (в сборке их ставят `routing`, `firewall`, `updates`,
    `reserve`, `backups`; поставщики чужой формы — переходный пакет). Ответ метода — `values["порт.метод"]`
    (функция — зовётся аргументами вызова); отказ — `errors["порт.метод"]`."""

    def __init__(self, trail: Trail, *, foreign: bool = False) -> None:
        self.trail = trail
        self.values: dict[str, Any] = {
            "traffic.active": None, "traffic.release": None, "policy.put": None, "filter.refresh": None,
            "filter.enabled": True, "releases.running": False,
            "releases.for_join": m.JoinRelease(version=VERSION, kit=False), "sections.of": {},
            "foreign_hello.take": False, "foreign_update.can": True, "foreign_update.start": None}
        self.errors: dict[str, BaseException] = {}
        self.traffic = self._port(slots_api.Traffic, "traffic", ("active", "release"))
        self.policy = self._port(slots_api.Policy, "policy", ("put",))
        self.filter = self._port(slots_api.Filter, "filter", ("refresh", "enabled"))
        self.releases = self._port(slots_api.Releases, "releases", ("running", "for_join"))
        self.sections = self._port(slots_api.Sections, "sections", ("of",))
        families = ("upd", "quorum", "restore") + (("u42",) if foreign else ())
        self.riders = tuple(RiderStub(f, trail) for f in families)
        self.foreign_hello = self._port(slots_api.ForeignHello, "foreign_hello", ("take",)) if foreign else None
        self.foreign_update = (self._port(slots_api.ForeignUpdate, "foreign_update", ("can", "start"))
                               if foreign else None)
        self.sessions: list[Any] = []                  # соединения, отданные поставщику `ForeignHello.take`

    def _port(self, proto: type, name: str, methods: Sequence[str]) -> Any:
        f = fake(proto, name)
        for meth in methods:
            f.answer_with(meth, self._rec(f"{name}.{meth}"))
        return f

    def _rec(self, name: str) -> Callable[..., Any]:
        def call(**args: Any) -> Any:
            self.trail.add("port", name, args)
            if name == "foreign_hello.take":
                self.sessions.append(args.get("session"))
            err = self.errors.get(name)
            if err is not None:
                raise err
            value = self.values.get(name)
            return value(**args) if callable(value) else value
        return call

    def set(self, name: str, value: Any) -> None:
        self.values[name] = value
        self.errors.pop(name, None)

    def fail(self, name: str, error: BaseException) -> None:
        self.errors[name] = error

    def rider(self, family: str) -> RiderStub:
        return next(r for r in self.riders if r.family == family)


# ── нижние вне области людей ─────────────────────────────────────────────────

class Lower:
    """Подставные `peers`, `health`, `notify.mail`, `channels.telegram`, `resolver`, `configs` с ответами по
    умолчанию из полей стенда (тест меняет поле — меняется ответ)."""

    def __init__(self) -> None:
        self.heads: list[Head] = []
        self.live: dict[str, list[Live]] = {}
        self.boot = Boot(id="boot-1", at=moment(T0))
        self.own_host = SERVER_HOST
        self.adapter = Adapter(on=True, number=1111111111, handle="srv_one_bot", name="Srv one")
        self.admin_resolver = Admin(addr=Addr4("10.8.0.1"), installed=True, serving=True)
        self.peers = fake(peers_api.Api, "peers.Api")
        self.peers.answer_with("ifaces", lambda: [Iface(name=IfName("awg0"), role="main", subnet=Net4("10.8.0.0/24"),
                                                        port=Port(51820), declared=None)])
        self.peers.answer_with("heads", lambda: list(self.heads))
        self.peers.answer_with("show", lambda iface: list(self.live.get(iface, [])))
        self.peers.answer_with("live_addrs", lambda iface: [a for h in self.heads if h.name == iface for a in h.addrs])
        self.health = fake(health_api.Api, "health.Api")
        self.health.answer_with("boot", lambda: self.boot)
        self.mail = fake(mail_api.Api, "notify.mail.Api")
        self.mail.answer("secret", None)
        self.telegram = fake(telegram_api.Api, "channels.telegram.Api")
        self.telegram.answer_with("adapter", lambda: self.adapter)
        self.resolver = fake(resolver_api.Api, "resolver.Api")
        self.resolver.answer_with("admin", lambda: self.admin_resolver)
        self.resolver.answer("admin_ensure", True)
        self.resolver.answer("admin_records_put", True)
        self.resolver.answer("intercept_refresh", True)
        self.configs = fake(configs_api.Api, "configs.Api")
        self.configs.answer_with("own_host", lambda: self.own_host)
        self.configs.answer("server_name", SERVER_NAME)
        self.configs.answer("keepalive", "25")

    def head(self, link: str, port: int, cidr: str, *, joining: bool = False) -> None:
        """Конфиг линка на хосте (так его видит `peers.heads`)."""
        srv, _ = sides(cidr)
        prefix = ipaddress.ip_network(cidr).prefixlen
        self.heads = [h for h in self.heads if h.name != link]
        self.heads.append(Head(name=IfName(link), port=Port(port), table_off=True, joining=joining,
                               addrs=(IfAddr4(f"{srv}/{prefix}"),)))

    def drop_head(self, link: str) -> None:
        self.heads = [h for h in self.heads if h.name != link]


# ── стенд ────────────────────────────────────────────────────────────────────

class Core:
    """Подставная служба хоста слотов: исходы по умолчанию — удача (шаги линка, пинг, установка не идёт, таблица
    адресов в туннеле), шлюзовая сторона линка — от подставного шлюза слота; каждый вызов — в общий журнал.
    `refuse`/`answer`/`heal` — сменить исход операции посреди теста."""

    def __init__(self, trail: Trail, low: Lower, gws: Mapping[int, Gw], links: Mapping[int, tuple[str, int, str]]
                 ) -> None:
        self.trail, self.low, self.gws, self.links = trail, low, gws, links
        self.host = FakeHost()
        for op, fn in self.defaults().items():
            self.host.answer_with(op, self._rec(op, fn))

    def defaults(self) -> dict[str, Callable[..., Any]]:
        join_how = {"stage": "staged", "revert": "reverted", "drop": "dropped"}
        rekey_how = {"stage": "staged", "commit": "committed", "revert": "reverted", "drop": "dropped"}
        return {
            "link.slot_put": lambda **a: Ran(end="ok", how="done"),
            "link.slot_join": lambda **a: Ran(end="ok", how=join_how[a["step"]]),
            "link.slot_rekey": lambda **a: Ran(end="ok", how=rekey_how[a["step"]]),
            "link.slot_reset": lambda **a: Ran(end="ok", how="done"),
            "link.slot_rollback": self._rollback,
            "link.slot_side": lambda **a: self._side(a["iface"]),
            "link.slot_ping": lambda **a: SlotPing(ms=12),
            "update.state": lambda **a: UpdateState(busy=False),
            "route.lanmap_put": lambda **a: True,
            "route.lanmap_present": lambda **a: True,
        }

    def _rollback(self, **args: Any) -> Ran[Any]:
        """Линк снят: конфига на хосте больше нет (так его потом увидит `peers.heads`)."""
        self.low.drop_head(str(args["link"].iface))
        return Ran(end="ok", how="done")

    def _side(self, iface: str) -> Conf:
        for n, gw in self.gws.items():
            link, port, cidr = self.links[n]
            if link == iface:
                return gw.side_conf(cidr, port)
        raise HostRefused(HostRefusal(op="link.slot_side", code="invalid", why="unknown"))

    def _rec(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def call(**args: Any) -> Any:
            self.trail.add("core", op, args)
            return fn(**args)
        return call

    def refuse(self, op: str, code: Any = "failed", *, why: str = "exit", detail: str = "DUMMY") -> None:
        """Дальше операция отказывает отказом службы хоста (вызов остаётся в журнале)."""
        err = HostRefused(HostRefusal(op=op, code=code, why=why, detail=detail))

        def refuse(**args: Any) -> Any:
            raise err
        self.host.reset(op).answer_with(op, self._rec(op, refuse))

    def answer(self, op: str, value: Any) -> None:
        """Дальше операция отвечает `value` (функция — аргументами вызова)."""
        fn = value if callable(value) else (lambda **a: value)
        self.host.reset(op).answer_with(op, self._rec(op, fn))

    def heal(self, op: str) -> None:
        self.host.reset(op).answer_with(op, self._rec(op, self.defaults()[op]))


class Late:
    """Порт `devices.Reserved` до сборки слотов (устройства собираются раньше): зовёт исполнение слотов."""

    def __init__(self) -> None:
        self.target: Any = None

    def __call__(self) -> set[Addr4]:
        if self.target is None:
            return set()
        return set(self.target())


class Slots(People):
    """Модуль `slots` над `access`, `identity`, `users`, `devices` — одна база, одни часы, один актор.

    `foreign=True` — сборка с поставщиками чужой формы (`ForeignHello`, `ForeignUpdate`, `Rider u42`); без него
    порты пусты, как в сборке без переходного пакета. `lifecycle` — подставные исполнения `devices.Lifecycle`
    модулей выше слотов (встают за исполнением слотов)."""

    def __init__(self, tmp_path: str | Path, *, settings: dict[str, object] | None = None, foreign: bool = False,
                 lifecycle: Sequence[Any] = ()) -> None:
        self.names = AREA
        self.role = "server"
        self.clock = FakeClock()
        self.kernel = kernel_db(Path(tmp_path) / "agent.db", tuple(module_def(x) for x in self.names))
        self._actor: list[str | None] = [None]
        self.layers = {}
        self._settings = {**DEFAULTS, **(settings or {})}
        self.binds = {}
        self.trail = Trail()
        self.up = Upper(self.trail, foreign=foreign)
        self.low = Lower()
        self.gws: dict[int, Gw] = {}
        self._links: dict[int, tuple[str, int, str]] = {}
        self.secrets_path = Path(tmp_path) / "secrets.env"
        self.core = Core(self.trail, self.low, self.gws, self._links)
        self.host = self.core.host
        self.wires, self.window, self.reserved = Wires(), Window(), Late()
        self.ports = {"wires": self.wires, "window": self.window, "reserved": self.reserved}
        self.extra_dependents = ()
        self.extra_lifecycle = tuple(lifecycle)
        self._build()
        self.trail.clear()

    # ── служба хоста ─────────────────────────────────────────────────────────
    def host_refuse(self, op: str, code: Any = "failed", *, why: str = "exit", detail: str = "DUMMY") -> None:
        self.core.refuse(op, code, why=why, detail=detail)

    def host_answer(self, op: str, value: Any) -> None:
        self.core.answer(op, value)

    def host_heal(self, op: str) -> None:
        self.core.heal(op)

    # ── сборка ───────────────────────────────────────────────────────────────
    def _seal(self) -> None:
        from awgbot.agent.access import serves as access_serves
        from awgbot.agent.identity import serves as identity_serves
        from tests5.people.devices import _make as devices_make
        from tests5.people.users._make import InvitesStandIn, users_profiled
        self._put("slots", _own(build_slots(self)))
        b = self.binds
        b["access.actors"].put(identity_serves.Actors(self.identity))
        b["access.fence"].put(access_serves.NoFence())
        b["identity.peer_named"].put(identity_serves.NoPeer())
        b["identity.completes.profile"].put(InvitesStandIn(self.users))
        b["identity.profiled"].put(users_profiled(self.users))
        dependents: list[Any] = []
        devices_make.seal_devices(self, dependents)
        b["users.dependents"].put(tuple(dependents))
        b["devices.lifecycle"].put((slots_lifecycle(self.slots),) + self.extra_lifecycle)
        self.reserved.target = slots_reserved(self.slots)
        b["slots.traffic"].put(self.up.traffic)
        b["slots.policy"].put(self.up.policy)
        b["slots.filter"].put(self.up.filter)
        b["slots.releases"].put(self.up.releases)
        b["slots.sections"].put(self.up.sections)
        b["slots.riders"].put(self.up.riders)
        if self.up.foreign_hello is not None:
            b["slots.foreign_hello"].put(self.up.foreign_hello)
            b["slots.foreign_update"].put(self.up.foreign_update)

    # ── чтения теста ─────────────────────────────────────────────────────────
    @property
    def slots(self) -> Any:
        return self.api("slots")

    def conf(self, name: str = "slots") -> Any:
        return self.layers[name].conf

    def tick(self, job: str) -> Any:
        return self.sched("slots").tick(job)

    def secrets(self) -> Any:
        from awgbot.agent.kernel.secretfile import EnvFile
        return EnvFile(self.secrets_path, [d.key for d in m.BOT_TOKENS])

    @contextlib.contextmanager
    def admin_acts(self, tg: int = 1) -> Iterator[None]:
        """Действия администратора из чата бота (`telegram:<tg>`)."""
        with self.as_(tg):
            yield

    # ── состояние, как его кладут сопряжение и программа переноса ────────────
    def admin_device(self, name: str = "Pi", tg: int = 1) -> Any:
        """Устройство администратора (заводит его администратор из чата); профиль администратора — при первом."""
        profile = self.users.admin()
        profile = profile.id if profile is not None else self.admin(tg)
        with self.as_(tg):
            return self.devices.add(profile, name).id

    def _row(self, n: int, device: Any, *, preferred: bool, lan: Sequence[str], label: str, lan_mode: bool,
             line: Mapping[str, object] | None) -> Gw:
        from awgbot.agent.kernel.state import State
        link, port, cidr = link_of(n)
        self._links[n] = (link, port, cidr)
        with self.kernel.tx(immediate=True, owner="slots") as cur:
            cur.execute("INSERT INTO gateways (id, device_id, link_if, link_port, link_cidr, preferred, lan_subnets, "
                        "label, lan_mode, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (n, int(device), link, port, cidr, 1 if preferred else 0, " ".join(lan), label,
                         1 if lan_mode else 0, self.clock.moment()))
            self.devices.gateway_put(device, True)
            if line is not None:
                State(self.kernel, "st_slots", owner="slots", strict=True).put(f"gwlink_line_{n}", json.dumps(line))
        self.low.head(link, port, cidr)
        gw = Gw(n, self.clock)
        self.gws[n] = gw
        return gw

    def usable_slot(self, n: int, device: Any = None, *, preferred: bool = False, lan: Sequence[str] = (),
                    label: str = "", lan_mode: bool = False) -> Gw:
        """Слот, заведённый сопряжением (догадка-заменитель до S6): строка, признак шлюза, конфиг линка на хосте."""
        device = self.admin_device(f"Pi{n}") if device is None else device
        return self._row(n, device, preferred=preferred, lan=lan, label=label, lan_mode=lan_mode, line=None)

    def transfer_slot(self, n: int, device: Any = None, *, version: str | None = "4.2.0", preferred: bool = False,
                      lan: Sequence[str] = (), label: str = "", lan_mode: bool = False,
                      line: Mapping[str, object] | None = None) -> Gw:
        """Слот, перенесённый с 4.2.x программой переноса: строка и ключ «чужая линия» (`told = false`)."""
        device = self.admin_device(f"Pi{n}") if device is None else device
        return self._row(n, device, preferred=preferred, lan=lan, label=label, lan_mode=lan_mode,
                         line=line if line is not None else transfer_line(version))

    def token_put(self, n: int, token: str = TOKEN) -> None:
        """Токен бота шлюза в секретах агента — так его раскладывает программа переноса (`GW_BOT_TOKEN_<N>`)."""
        self.secrets().put(f"GW_BOT_TOKEN_{n}", token)


def _own(made: Any) -> Any:
    return made[0] if isinstance(made, tuple) else made


def build_slots(w: Slots) -> Any:
    """Догадка: подпись сборки `slots` (одно место на стыке)."""
    from awgbot.agent.slots import build as slots_build
    from awgbot.agent.slots._host import core as slots_host
    return slots_build.build(
        w.base("slots"), host=slots_host.Core(w.host), secrets=w.secrets(), identity=w.identity, mail=w.low.mail,
        telegram=w.low.telegram, health=w.low.health, users=w.users, devices=w.devices, peers=w.low.peers,
        resolver=w.low.resolver, configs=w.low.configs, traffic=w.bind("slots.traffic"),
        policy=w.bind("slots.policy"), filter=w.bind("slots.filter"), releases=w.bind("slots.releases"),
        sections=w.bind("slots.sections"), riders=w.bind("slots.riders"),
        foreign_hello=w.bind("slots.foreign_hello"), foreign_update=w.bind("slots.foreign_update"))


def slots_lifecycle(api: Any) -> Any:
    """Исполнение `devices.Lifecycle` — `slots/serves.py::Lifecycle(slots_api)` (`devices/build.py`)."""
    from awgbot.agent.slots import serves as slots_serves
    return slots_serves.Lifecycle(api)


def slots_reserved(api: Any) -> Any:
    """Исполнение `devices.Reserved` — `slots/serves.py::Reserved(slots_api)` (`devices/build.py`)."""
    from awgbot.agent.slots import serves as slots_serves
    return slots_serves.Reserved(api)


def slots_lan(api: Any) -> Any:
    """Исполнение `configs.Lan` — `slots/serves.py::Lan(slots_api)` (`configs/build.py`)."""
    from awgbot.agent.slots import serves as slots_serves
    return slots_serves.Lan(api)


def why(e: Any) -> tuple[str, object]:
    """Код и причина отказа из `pytest.raises(ApiError)`."""
    return e.value.name, e.value.data.get("why")


__all__ = ["AREA", "Core", "DEFAULTS", "FIRST_LINK", "Gw", "Late", "Lower", "RiderStub", "SERVER_HOST", "Slots", "TOKEN",
           "TOKEN_2", "Trail", "Upper", "build_slots", "key", "link_name", "link_of", "moment", "sides",
           "slots_lan", "slots_lifecycle", "slots_reserved", "transfer_line", "why"]
