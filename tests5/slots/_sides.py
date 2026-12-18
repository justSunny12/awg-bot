"""Стороны стенда слотов вокруг модуля: общий журнал портов и службы хоста (`Trail`), порты к верхним (`Upper`,
`RiderStub`), нижние вне области людей (`Lower`) и подставная служба хоста (`Core`). Собирает их стенд
(`_make.Slots`); имена переэкспортирует `_make.py`.

Ответы нижних по умолчанию, которых требуют документ, сопряжение и смена ключей (`resolver.users`,
`configs.of_gateway`, `peers.params`), ставит `Lower.defaults()` — и только тем операциям, чей исход тест (или
стенд-наследник) ещё не задал (`Fake.programmed`): умолчание не встаёт в очередь перед ответом теста.
"""
from __future__ import annotations

import ipaddress
import json
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping, Sequence

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs.model import Config
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Boot
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Head, Iface, Live, Opt, Params
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import AdminState, Users
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Held, Key, TzName, Zone
from awgbot.agent.slots import needs as slots_needs
from awgbot.agent.slots import model as m
from awgbot.agent.wire import keys
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.core.link.model import Conf, SlotPing
from awgbot.core.model import Ran
from awgbot.core.update.model import UpdateState
from awgbot.proto.errors import HostRefusal
from awgbot.proto.release import VERSION
from awgbot.proto.types import Addr4, Bytes, IfAddr4, IfName, Moment, Net4, Port, WgKey
from tests5.kit import FakeHost, fake
from tests5.kit.clock import T0

from ._gw import OBF, SERVER_HOST, Gw, key, sides

SERVER_NAME = "srv-one"
OWN_RESOLVER = "10.8.0.1"


def moment(at: Any) -> Moment:
    return Moment(at.isoformat(timespec="seconds"))


def uplink_text(device: Any, priv: str | None = None) -> str:
    """Конфиг устройства слота в форме аплинка (без `DNS`, `Table = off`) — так его отдаёт `configs.of_gateway`;
    `priv` — закрытый ключ записи устройства (`devices.secret`): сервер шлёт аплинк, только если ключ конфига отвечает
    открытому ключу устройства слота. Не назван — заглушка (стенд без устройств)."""
    priv = priv or key(0x60 + int(device) % 0x40)
    return ("[Interface]\nPrivateKey = " + priv + "\nAddress = 10.8.0.9/32\nTable = off\n"
            "Jc = 4\nH1 = 1234\n\n[Peer]\nPublicKey = " + key(0x20) + "\nPresharedKey = " + key(0x21)
            + "\nAllowedIPs = 0.0.0.0/0\nEndpoint = " + SERVER_HOST + ":51820\nPersistentKeepalive = 25\n")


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
    `backups`). Ответ метода — `values["порт.метод"]`
    (функция — зовётся аргументами вызова); отказ — `errors["порт.метод"]`."""

    def __init__(self, trail: Trail) -> None:
        self.trail = trail
        self.values: dict[str, Any] = {
            "traffic.active": None, "traffic.release": None, "traffic.forget": None, "traffic.mark": 1, "traffic.on": True, "policy.put": None, "filter.refresh": None,
            "filter.enabled": True, "releases.running": False, "releases.in_flight": False,
            "releases.for_join": m.JoinRelease(version=VERSION, kit=False)}
        self.errors: dict[str, BaseException] = {}
        self.traffic = self._port(slots_needs.Traffic, "traffic", ("active", "release", "forget", "mark", "on"))
        self.policy = self._port(slots_needs.Policy, "policy", ("put",))
        self.filter = self._port(slots_needs.Filter, "filter", ("refresh", "enabled"))
        self.releases = self._port(slots_needs.Releases, "releases", ("running", "in_flight", "for_join"))
        self.riders = tuple(RiderStub(f, trail) for f in ("upd", "restore"))

    def _port(self, proto: type, name: str, methods: Sequence[str]) -> Any:
        f = fake(proto, name)
        for meth in methods:
            f.answer_with(meth, self._rec(f"{name}.{meth}"))
        return f

    def _rec(self, name: str) -> Callable[..., Any]:
        def call(**args: Any) -> Any:
            self.trail.add("port", name, args)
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

# действующие значения настроек сервера, которые едут шлюзам разделом наблюдения (`slots.cfg.desired.WATCH_FROM`):
# умолчания объявлений; тест меняет `Lower.server_conf` — меняется ответ `settings.values`
SERVER_WATCH: Mapping[str, object] = {
    "app.scheduler.monitor_minutes": 3, "app.monitoring.alert_streak": 5,
    "app.monitoring.service_failure_alert_loud": True, "resource_alerts.enabled": True,
    "resource_alerts.thresholds_percent.cpu": 80, "resource_alerts.thresholds_percent.ram": 80,
    "resource_alerts.thresholds_percent.disk": 80, "app.gateway.temp_alert_c": 75,
    "notifications.email_fallback": False}
SERVER_ZONE = "Europe/Moscow"


class Lower:
    """Подставные `peers`, `health`, `notify.mail`, `notify.eventq`, `settings`, `channels.telegram`, `resolver`, `configs` с ответами
    по умолчанию из полей стенда (тест меняет поле — меняется ответ)."""

    def __init__(self) -> None:
        self.heads: list[Head] = []
        self.live: dict[str, list[Live]] = {}
        self.boot = Boot(id="boot-1", at=moment(T0))
        self.own_host = SERVER_HOST
        self.adapter = Adapter(on=True, number=1111111111, handle="srv_one_bot", name="Srv one")
        self.admin_resolver = AdminState(addr=Addr4("10.8.0.1"), installed=True)
        self.peers = fake(peers_api.Api, "peers.Api")
        self.peers.answer_with("ifaces", lambda: [Iface(name=IfName("awg0"), role="main", subnet=Net4("10.8.0.0/24"),
                                                        port=Port(51820), declared=None)])
        self.peers.answer("former", [])
        self.peers.answer_with("heads", lambda: list(self.heads))
        self.peers.answer_with("show", lambda iface: list(self.live.get(iface, [])))
        self.peers.answer_with("live_addrs", lambda iface: [a for h in self.heads if h.name == iface for a in h.addrs])
        self.health = fake(health_api.Api, "health.Api")
        self.health.answer_with("boot", lambda: self.boot)
        self.mail = fake(mail_api.Api, "notify.mail.Api")
        self.mail.answer("secret", None)
        self.mail.answer("fallback_on", False)
        self.eventq = fake(eventq_api.Api, "notify.eventq.Api")
        self.eventq.answer("adopt", "put")
        self.eventq.answer("forget", 0)
        self.server_conf: dict[str, object] = dict(SERVER_WATCH)
        self.zone_name = SERVER_ZONE
        self.settings = fake(settings_api.Api, "settings.Api")
        self.settings.answer_with("values", lambda keys: [Held(key=Key(k), value=json.dumps(self.server_conf[k]))
                                                          for k in keys if k in self.server_conf])
        self.settings.answer_with("zone", lambda: Zone(name=TzName(self.zone_name), source="conf", host=TzName("UTC")))
        self.telegram = fake(telegram_api.Api, "channels.telegram.Api")
        self.telegram.answer_with("adapter", lambda: self.adapter)
        self.resolver = fake(resolver_api.Api, "resolver.Api")
        self.resolver.answer_with("admin_state", lambda: self.admin_resolver)     # `admin` (с пробой) — не задан
        self.resolver.answer_with("admin_addr", lambda: self.admin_resolver.addr)
        self.resolver.answer("admin_records_put", True)
        self.configs = fake(configs_api.Api, "configs.Api")
        self.configs.answer_with("own_host", lambda: self.own_host)
        self.configs.answer("server_name", SERVER_NAME)
        self.configs.answer("keepalive", "25")
        self.devices: Any = None                       # записи устройств стенда (ставит `_make.Slots._seal`)

    def device_priv(self, device: Any) -> str | None:
        """Закрытый ключ записи устройства (`devices.secret`); устройств у стенда нет — `None`."""
        if self.devices is None:
            return None
        got = self.devices.secret(device).private_key
        return str(got) if got else None

    def defaults(self) -> None:
        """Ответы по умолчанию документу, сопряжению и смене ключей — только незаданным операциям: свой резолвер
        пользователей, конфиг устройства в форме аплинка на ключе записи устройства, параметры интерфейса
        пользователей с обфускацией без I1."""
        if not hasattr(self, "users_state"):             # тест меняет поле — меняется ответ
            self.users_state = Users(dns1=Addr4(OWN_RESOLVER), dns2=None, own=Addr4(OWN_RESOLVER), mode="private",
                                     decision="none", installed=True, listen=[Addr4(OWN_RESOLVER)], active=True)
        if not self.resolver.programmed("users"):
            self.resolver.answer_with("users", lambda: self.users_state)
        if not self.configs.programmed("of_gateway"):
            self.configs.answer_with("of_gateway", lambda device: Config(
                device=device, conf=uplink_text(device, self.device_priv(device)), vpn="vpn://DUMMY"))
        if not self.peers.programmed("params"):
            self.peers.answer_with("params", lambda iface: Params(
                iface=IfName(iface), pub=key(0x20), psk=key(0x21), port=Port(51820),
                opts=tuple(Opt(key=k, value=v) for k, v in OBF)))

    def head(self, link: str, port: int, cidr: str, *, joining: bool = False) -> None:
        """Конфиг линка на хосте (так его видит `peers.heads`)."""
        srv, _ = sides(cidr)
        prefix = ipaddress.ip_network(cidr).prefixlen
        self.heads = [h for h in self.heads if h.name != link]
        self.heads.append(Head(name=IfName(link), port=Port(port), table_off=True, joining=joining,
                               addrs=(IfAddr4(f"{srv}/{prefix}"),)))

    def drop_head(self, link: str) -> None:
        self.heads = [h for h in self.heads if h.name != link]


class NamesStub:
    """Порт сети сборки слотов (`slots._net.Names`): разрешение собственного имени сервера. Ответ — `answers[имя]`
    (адреса строками либо исключение `OSError`); имени нет — `OSError`, как у DNS без ответа. Вызовы — `calls` по
    порядку (имена). Настоящих запросов DNS стенд не делает."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {}
        self.calls: list[str] = []
        self.host = "srv-one"                            # имя хоста сервера, как его знает система

    def hostname(self) -> str:
        return self.host

    def resolve(self, name: str) -> list[str]:
        self.calls.append(name)
        got = self.answers.get(name)
        if isinstance(got, BaseException):
            raise got
        if got is None:
            raise OSError(f"{name}: DUMMY no answer")
        return [str(a) for a in got]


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
            "iface.params": lambda **a: self._params(a["iface"]),
            "iface.psk": lambda **a: "DUMMY-psk",              # секретное чтение отвечает удачей: сторож видит сам вызов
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

    def _params(self, iface: str) -> Any:
        """Открытое конфига линка сервера: его открытый ключ — тот, что шлюзовая сторона несёт пиром."""
        from awgbot.core.iface.model import Params as CoreParams
        from awgbot.proto.types import WgKey
        for n, gw in self.gws.items():
            link, port, cidr = self.links[n]
            if link == iface:
                side = gw.side_conf(cidr, port)
                pub = next(ln.value for ln in side.lines if ln.section == "Peer" and ln.key == "PublicKey")
                return CoreParams(pub=WgKey(pub), port=port, opts=())
        raise HostRefused(HostRefusal(op="iface.params", code="invalid", why="unknown"))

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


class LinkFacts:
    """Живое линка и отказы `peers` — помощники стенда слотов (`Slots` берёт их наследованием): что ядро говорит о
    линке слота (`w.live`), интерфейс не поднят (`w.down`), порт сменён руками (`w.hand_port`), конфиг линка без
    строки слота (`w.orphan_head`), отказ и возврат чтения `peers` (`w.peers_fail`, `w.peers_heal`)."""
    low: Lower
    clock: Any
    gws: Any
    _links: dict[int, tuple[str, int, str]]

    def _link_of(self, n: int) -> tuple[str, int, str]:
        raise NotImplementedError

    def gw_side(self, n: int) -> str:
        raise NotImplementedError

    def live(self, n: int, *, age: timedelta = timedelta(0), handshake: datetime | None = None,
             endpoint: str | None = None, rx: int = 0, tx: int = 0) -> Live:
        """Пир линка слота `n` со слов ядра (`peers.show`): ключ шлюзовой стороны, адрес шлюза в /30, рукопожатие
        `age` назад (или в момент `handshake`), счётчики."""
        gw = self.gws[n]
        shake = handshake if handshake is not None else self.clock.now() - age
        peer = Live(pub=WgKey(keys.pubkey_of(gw.priv)), endpoint=endpoint, allowed=(Net4(f"{self.gw_side(n)}/32"),),
                    handshake=moment(shake), rx=Bytes(rx), tx=Bytes(tx))
        self.low.live[self._links.get(n, self._link_of(n))[0]] = [peer]
        return peer

    def down(self, *links: str) -> None:
        """Интерфейсы `links` в ядре не подняты: `peers.live_addrs` отвечает пусто (конфиги на месте)."""
        gone = set(links)
        self.low.peers.reset("live_addrs").answer_with(
            "live_addrs", lambda iface: [] if iface in gone else
            [a for h in self.low.heads if h.name == iface for a in h.addrs])

    def peers_fail(self, op: str, *, code: str = "failed", why: str = "exit") -> None:
        """`peers.<op>` дальше отказывает отказом службы хоста `code{why}` (вложенной формой модуля). По умолчанию —
        `failed{exit}`: у `show` это «интерфейса в ядре нет», у прочих чтений — «не узнать»; служба хоста молчит —
        `code="unavailable", why="connect"`."""
        self.low.peers.reset(op).refuse(op, "unavailable", {"via": "core", "op": f"iface.{op}", "code": code,
                                                            "why": why, "detail": "DUMMY"})

    def peers_heal(self, op: str) -> None:
        """Вернуть `peers.<op>` к ответам стенда."""
        answers: dict[str, Callable[..., Any]] = {
            "heads": lambda: list(self.low.heads),
            "show": lambda iface: list(self.low.live.get(iface, [])),
            "live_addrs": lambda iface: [a for h in self.low.heads if h.name == iface for a in h.addrs]}
        self.low.peers.reset(op).answer_with(op, answers[op])

    def hand_port(self, n: int, port: int) -> None:
        """Порт живого конфига линка слота `n` сменили руками (так его видит `peers.heads`)."""
        link, _, cidr = self._link_of(n)
        self.low.head(link, port, cidr)

    def orphan_head(self, n: int) -> None:
        """Конфиг линка номера `n` на хосте без строки слота и без заявки (хвост)."""
        self.low.head(*self._link_of(n))


__all__ = ["Core", "LinkFacts", "Lower", "NamesStub", "OWN_RESOLVER", "RiderStub", "SERVER_NAME", "Trail", "Upper",
           "uplink_text"]
