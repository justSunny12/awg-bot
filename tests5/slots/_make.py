"""Общий стенд области «слоты и канал шлюза» (сервер) и все догадки о сборке модуля slots — в одном месте.

Стенд — модуль `slots` над настоящими нижними области людей (`access`, `identity`, `users`, `devices` — строка
слота ссылается на запись устройства: `gateways.device_id → devices`, без каскада, а уход записи доходит до
слотов портом `devices.Lifecycle`), подставной службой хоста и нижними вне области людей (`_sides.py`), записывающими
портами верхних (`Traffic`, `Policy`, `Filter`, `Releases`, `Sections`, `Rider` трёх семейств и, по слову теста,
поставщики чужой формы `ForeignHello`, `ForeignUpdate` с исполнителем `Rider` семейства `u42`), подставным шлюзом
`Gw` (`_gw.py`) — вторым концом канала над настоящим проводом — и транспортом канала в памяти (`_pipe.py`).

Что из договора (`agent/slots/api.py`, `model/**`, `build.py`; соседи — `devices/api.py`, `devices/build.py`,
`configs/build.py`; служба хоста — `core/link/api.py`, `core/route/api.py`, `core/update/api.py`):
- подпись сборки — докстрока `slots/build.py`: `build(base, *, host, secrets, identity, mail, telegram, health,
  users, devices, peers, resolver, configs, traffic, policy, filter, releases, sections, riders, foreign_hello,
  foreign_update, monotonic, feeds_path, transport, names)`; сторона хоста — `_host/core.py::Core(client)`; места портов
  — `Bind`, поставщики чужой формы без пакета — не поставлены;
- исполнения портов нижних — `slots/serves.py` над `Api` этой сборки: `Lifecycle`, `Reserved`, `Lan`;
- состав строки `gateways` и ключ «чужая линия» `gwlink_line_N` — вход программы переноса 4.2.x (`transfer_slot`
  кладёт их так же, как программа переноса);
- ключ канала — `envelope.channel_key` от закрытого ключа шлюзовой стороны линка (`link.slot_side` → `Gw.side_conf`);
- слушатель канала открывает соединения через шов `transport` сборки (`channel/transport.py`); слот узнаётся по
  паре адресов соединения (адрес сервера и адрес шлюза в /30 линка).

Догадки (правятся здесь на стыке):
- имена линков: слот 1 — `awglink`, слот N ≥ 2 — `awglinkN` (как 4.2.0); порт и /30 линка слота — из настроек
  стенда `app.routing.link_ports`/`link_cidrs` (умолчания — `model.LINK_PORTS`/`LINK_CIDRS`);
- строка слота без ключа «чужая линия» (`usable_slot`) — заменитель слота, заведённого сопряжением;
- шаги старта модулей стенд исполняет при сборке (`kernel.starts.run`); журнал `trail` после сборки чист;
- сборку зовёт `Slots._seal` своей ссылкой: стенд порции, подменивший атрибут модуля `build_slots`, сборку не
  меняет (путь файла фидов и транспорт общий стенд передаёт сам).

Соединение со слушателем — один способ для всех порций: транспорт в памяти (`w.pipe`), задача `slots.channel`
стенда встаёт сама при первом соединении (`w.listen()` — явно). Входы: `w.connect(n, gw)` / `w.session(n, gw)` —
соединение со словами провода (`_pipe.GwConn`); `w.channel_dial(local=, peer=)` и `w.gws[n].transport.connect()` —
соединение байтами (`_pipe.End`: `send`, `recv`, `read`, `line`, `closed`, `close`); новая сессия шлюза —
`_gw.again`/`_gw.fresh`; слово мимо словаря — `_gw.raw_word`. Срок первого слова — по `w.clock.shift`.

Что ещё даёт: `w.trail`, `w.up`, `w.low` (`_sides.py`); `w.dns` — порт сети сборки (`_sides.NamesStub`);
`w.host_refuse/answer/heal`; живое линка и отказы `peers` — `w.live(n)`, `w.down(*links)`, `w.hand_port(n, port)`, `w.orphan_head(n)`, `w.peers_fail(op)`,
`w.peers_heal(op)`; перезапуск агента — `w.restart()`; `w.transfer_slot`, `w.usable_slot`, `w.admin_device`,
`w.token_put`.
"""
from __future__ import annotations

import contextlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from awgbot.agent.slots import model as m
from awgbot.proto.release import VERSION
from awgbot.proto.types import Moment
from tests5.kit import FakeClock, kernel_db, module_def
from tests5.kit.clock import T0
from tests5.people.devices._make import Window, Wires
from tests5.people.users._make import People

from . import _pipe
from ._gw import OBF, SERVER_HOST, Gw, again, fresh, key, raw_word, sides
from ._sides import SERVER_NAME, Core, LinkFacts, Lower, NamesStub, RiderStub, Trail, Upper, moment

AREA = ("access", "identity", "users", "devices", "slots")
TOKEN = "1234567890:DUMMYdummyDUMMYdummyDUMMYdummyDUM"   # токен бота шлюза формы Telegram (заглушка)
TOKEN_2 = "1234567891:DUMMYdummyDUMMYdummyDUMMYdummyDUM"
FIRST_LINK = "awglink"
DEFAULTS: dict[str, object] = {"app.routing.gw_interface": FIRST_LINK}   # слоты развёрнуты


def link_name(n: int) -> str:
    """Догадка: имя линка слота `n` (слот 1 — `awglink`, иначе `awglinkN`)."""
    return FIRST_LINK if n == 1 else f"{FIRST_LINK}{n}"


def _pick(values: Sequence[object], n: int, fallback: object) -> object:
    return values[n - 1] if n <= len(values) else fallback


def link_of(n: int, settings: Mapping[str, object] | None = None) -> tuple[str, int, str]:
    """Имя, порт и подсеть линка слота `n` по настройкам (`settings`; нет ключа — умолчания `LINK_PORTS`,
    `LINK_CIDRS`)."""
    s = settings or {}
    ports = list(s.get(m.LINK_PORTS.key, m.LINK_PORTS.default))          # type: ignore[call-overload]
    cidrs = list(s.get(m.LINK_CIDRS.key, m.LINK_CIDRS.default))          # type: ignore[call-overload]
    port = _pick(ports, n, 20000 + n)
    cidr = _pick(cidrs, n, f"10.99.99.{4 * (n - 1)}/30")
    return link_name(n), int(port), str(cidr)                             # type: ignore[call-overload]


def transfer_line(version: str | None = "4.2.0", *, since: Moment | None = None, told: bool = False,
                  line: str | None = None, need: str = VERSION, gateway: bool = True) -> dict[str, object]:
    """Значение ключа «чужая линия» так, как его кладёт программа переноса (`told = false`, `line` пусто)."""
    return {"version": version, "line": line, "need": need, "gateway": gateway,
            "since": since or moment(T0), "told": told}


class Clock(FakeClock):
    """Часы стенда: сдвиг будит ждущих сроком этих часов (транспорт в памяти)."""

    def __init__(self) -> None:
        super().__init__()
        self.watchers: list[Callable[[], None]] = []

    def shift(self, **delta: float) -> datetime:
        at = super().shift(**delta)
        for fn in list(self.watchers):
            fn()
        return at

    def set(self, at: datetime) -> None:
        super().set(at)
        for fn in list(self.watchers):
            fn()


class Late:
    """Порт `devices.Reserved` до сборки слотов (устройства собираются раньше): зовёт исполнение слотов."""

    def __init__(self) -> None:
        self.target: Any = None

    def __call__(self) -> set[Any]:
        if self.target is None:
            return set()
        return set(self.target())


class Dial:
    """`Gw.transport` шлюза слота: соединение байтами со слушателем на адресе сервера линка слота."""

    def __init__(self, gws: "Gws", slot: int) -> None:
        self._gws, self.slot = gws, slot

    def connect(self) -> _pipe.End:
        w = self._gws.stand
        return w.channel_dial(local=w.srv_side(self.slot), peer=w.gw_side(self.slot))


class Gws(dict[int, Gw]):
    """Подставные шлюзы слотов: шлюзу, поставленному в стенд, — свой `transport` (если его нет)."""

    def __init__(self, stand: "Slots") -> None:
        super().__init__()
        self.stand = stand

    def __setitem__(self, n: int, gw: Gw) -> None:
        if getattr(gw, "transport", None) is None:
            gw.transport = Dial(self, n)
        super().__setitem__(n, gw)


class Slots(LinkFacts, People):
    """Модуль `slots` над `access`, `identity`, `users`, `devices` — одна база, одни часы, один актор.

    `foreign=True` — сборка с поставщиками чужой формы (`ForeignHello`, `ForeignUpdate`, `Rider u42`); без него
    порты пусты, как в сборке без переходного пакета. `lifecycle` — подставные исполнения `devices.Lifecycle`
    модулей выше слотов (встают за исполнением слотов)."""

    def __init__(self, tmp_path: str | Path, *, settings: dict[str, object] | None = None, foreign: bool = False,
                 lifecycle: Sequence[Any] = ()) -> None:
        self.names = AREA
        self.role = "server"
        self.clock = Clock()
        self.kernel = kernel_db(Path(tmp_path) / "agent.db", tuple(module_def(x) for x in self.names))
        self._actor: list[str | None] = [None]
        self.layers = {}
        self._settings = {**DEFAULTS, **(settings or {})}
        self.binds = {}
        self.trail = Trail()
        self.up = Upper(self.trail, foreign=foreign)
        self.low = Lower()
        self.gws: Gws = Gws(self)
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
    def _build(self) -> None:
        self.gws.stand = self                          # перезапуск: шлюзы ходят к новой сборке
        super()._build()

    def _seal(self) -> None:
        from awgbot.agent.access import serves as access_serves
        from awgbot.agent.identity import serves as identity_serves
        from tests5.people.devices import _make as devices_make
        from tests5.people.users._make import InvitesStandIn, users_profiled
        self.low.devices = self.devices
        self.low.defaults()
        self._put("slots", _own(_assemble(self)))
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

    def restart(self) -> "Slots":
        """Агент перезапущен: та же база, хост, нижние, секреты и шлюзы; память процесса, сборка и транспорт —
        новые (слушатель прежнего «процесса» остановится при первом соединении нового)."""
        new = object.__new__(type(self))
        new.__dict__.update({k: v for k, v in self.__dict__.items() if k not in _PROCESS})
        new._actor = [None]
        new.layers, new.binds = {}, {}
        new.wires, new.window, new.reserved = Wires(), Window(), Late()
        new.ports = {"wires": new.wires, "window": new.window, "reserved": new.reserved}
        new.extra_dependents = ()
        new._build()
        new.trail.clear()
        return new

    # ── чтения теста ─────────────────────────────────────────────────────────
    @property
    def slots(self) -> Any:
        return self.api("slots")

    @property
    def built(self) -> Any:
        return self.layers["slots"].built

    def conf(self, name: str = "slots") -> Any:
        return self.layers[name].conf

    def tick(self, job: str) -> Any:
        return self.sched("slots").tick(job)

    def secrets(self) -> Any:
        from awgbot.agent.kernel.secretfile import EnvFile
        return EnvFile(self.secrets_path, [d.key for d in m.BOT_TOKENS])

    def feeds_path(self) -> Path:
        """Файл фидов стенда (во временном каталоге стенда; имя — как у порции состояния шлюза)."""
        given = self.__dict__.get("feeds_file")
        path = Path(given) if given is not None else self.secrets_path.parent / "data" / "lan-feeds.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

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

    def _link_of(self, n: int) -> tuple[str, int, str]:
        """Имя, порт и /30 линка слота `n` — по настройкам этого стенда."""
        return link_of(n, self._settings)

    def _row(self, n: int, device: Any, *, preferred: bool, lan: Sequence[str], label: str, lan_mode: bool,
             line: Mapping[str, object] | None) -> Gw:
        from awgbot.agent.kernel.state import State
        link, port, cidr = self._link_of(n)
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
        self._relisten()
        return gw

    def _relisten(self) -> None:
        """Строка слота заведена мимо сопряжения при работающем слушателе: слушатель сверяет состав сейчас —
        словом части канала `relisten` (его зовёт часть сопряжения, когда появляется линк заявки; догадка стенда —
        единственный вход стенда во внутренний протокол частей)."""
        if self._running():
            self.built.api._ctx.parts.channel.relisten()

    def usable_slot(self, n: int, device: Any = None, *, preferred: bool = False, lan: Sequence[str] = (),
                    label: str = "", lan_mode: bool = False) -> Gw:
        """Слот, заведённый сопряжением (заменитель): строка, признак шлюза, конфиг линка на хосте."""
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

    @property
    def dns(self) -> NamesStub:
        """Порт сети сборки (`names`): собственное имя сервера; один на стенд, переживает перезапуск."""
        got = self.__dict__.get("_dns")
        if got is None:
            got = NamesStub()
            self._dns = got
        return got

    # ── канал: транспорт в памяти ────────────────────────────────────────────
    @property
    def pipe(self) -> _pipe.Pipe:
        got = self.__dict__.get("_pipe")
        if got is None:
            got = _pipe.Pipe(self.clock)
            self.clock.watchers.append(got.tick)
            self._pipe = got
        return got

    def transport(self) -> Any:
        """Что стенд даёт сборке аргументом `transport` (`None` — TCP по умолчанию)."""
        return self.pipe

    @property
    def port(self) -> int:
        """Нынешний порт канала (настройка стенда)."""
        return int(self._settings.get(m.CHANNEL_PORT.key, m.CHANNEL_PORT.default))   # type: ignore[call-overload]

    def srv_side(self, n: int) -> str:
        return sides(self._links.get(n, self._link_of(n))[2])[0]

    def gw_side(self, n: int) -> str:
        return sides(self._links.get(n, self._link_of(n))[2])[1]

    def task(self) -> Any:
        found = [t for t in self.built.tasks if t.name == "slots.channel"]
        assert len(found) == 1, f"долгой задачи slots.channel нет в Built.tasks: {[t.name for t in self.built.tasks]}"
        return found[0]

    def _start(self) -> _pipe.Runner:
        run = _pipe.start(self.task(), self, lambda other: getattr(other, "kernel", None) is self.kernel)
        self.__dict__.setdefault("_runners", []).append(run)
        return run

    def listen(self, *slots: int) -> _pipe.Runner:
        """Запустить слушатель и дождаться его на адресах линков `slots` (по умолчанию — всех слотов стенда)."""
        run = self._start()
        for n in slots or tuple(s.id for s in self.slots.list()):
            addr = self.srv_side(n)
            assert self._listening(addr, run), f"слушатель канала не встал на {addr}:{self.port}"
            assert run.error is None, f"задача slots.channel упала: {run.error!r}"
        return run

    def _listening(self, addr: str, run: _pipe.Runner) -> bool:
        return bool(_pipe.wait(lambda: self.pipe.listening(addr, self.port) or run.error is not None)) \
            and run.error is None

    def _running(self) -> bool:
        return any(r.thread.is_alive() and not r.stop.is_set() for r in self.__dict__.get("_runners", []))

    def channel_dial(self, *, local: str, peer: str) -> _pipe.End:
        """Шлюз с адреса `peer` подключается к слушателю на `local` (слушатель стенда встаёт сам)."""
        if not self._running():
            self._start()
        return self.pipe.dial(local, self.port, peer)

    def connect(self, n: int, gw: Gw | None = None, *, local: str | None = None, peer: str | None = None
                ) -> _pipe.GwConn:
        """Соединение со словами провода: шлюз `gw` (по умолчанию — шлюз слота) с адреса шлюза своего слота
        приходит на адрес сервера линка слота `n`."""
        gw = gw or self.gws[n]
        end = self.channel_dial(local=local or self.srv_side(n), peer=peer or self.gw_side(gw.slot))
        conn = _pipe.GwConn(gw, end)
        self.__dict__.setdefault("_conns", []).append(conn)
        return conn

    def session(self, n: int, gw: Gw | None = None) -> tuple[_pipe.GwConn, Any]:
        """Открытая сессия слота `n`: соединение и первое слово сервера; сервер успел пометить канал живым."""
        conn = self.connect(n, gw)
        first = conn.open()
        assert _pipe.wait(lambda: self.slots.channel_alive(n)), "сессия открыта, а канал слота не живой"
        return conn, first

    def close(self) -> None:
        """Конец теста: соединения закрыты, слушатели остановлены."""
        for conn in self.__dict__.get("_conns", []):
            conn.close()
        for run in self.__dict__.get("_runners", []):
            run.halt()


_PROCESS = frozenset({"_actor", "layers", "binds", "wires", "window", "reserved", "ports", "extra_dependents",
                      "_pipe", "_runners", "_conns"})


def _own(made: Any) -> Any:
    return made[0] if isinstance(made, tuple) else made


def _assemble(w: Slots) -> Any:
    """Сборка `slots` стенда (подпись — докстрока `slots/build.py`)."""
    from awgbot.agent.slots import build as slots_build
    from awgbot.agent.slots._host import core as slots_host
    return slots_build.build(
        w.base("slots"), host=slots_host.Core(w.host), secrets=w.secrets(), identity=w.identity, mail=w.low.mail,
        telegram=w.low.telegram, health=w.low.health, users=w.users, devices=w.devices, peers=w.low.peers,
        resolver=w.low.resolver, configs=w.low.configs, traffic=w.bind("slots.traffic"),
        policy=w.bind("slots.policy"), filter=w.bind("slots.filter"), releases=w.bind("slots.releases"),
        sections=w.bind("slots.sections"), riders=w.bind("slots.riders"),
        foreign_hello=w.bind("slots.foreign_hello"), foreign_update=w.bind("slots.foreign_update"),
        monotonic=w.clock.monotonic, feeds_path=w.feeds_path(), transport=w.transport(), names=w.dns)


build_slots = _assemble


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


__all__ = ["AREA", "Clock", "Core", "DEFAULTS", "Dial", "FIRST_LINK", "Gw", "Gws", "Late", "Lower", "NamesStub", "OBF",
           "RiderStub",
           "SERVER_HOST", "SERVER_NAME", "Slots", "TOKEN", "TOKEN_2", "Trail", "Upper", "again", "build_slots",
           "fresh", "key", "link_name", "link_of", "moment", "raw_word", "sides", "slots_lan", "slots_lifecycle",
           "slots_reserved", "transfer_line", "why"]
