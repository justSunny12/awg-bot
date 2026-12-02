"""Стенд двух ролей: сервер и шлюз в одном стенде — две собранные роли со своими моделями хоста, общими часами и
каналом линка в памяти через швы транспорта обеих сторон; у каждой роли — свой бот на её сокете.

    async with pair(tmp_path, monkeypatch, sockdir) as p:
        await world_admin.admin(p.server.world)      # администратор сервера
        await world_gw.admin(p.gateway.world)        # администратор шлюза
        async with p.sessions():                      # слушатель канала сервера и сессия шлюза — в своих потоках
            …

Канал — настоящие слушатель слотов (`slots.channel`) и клиент шлюза (`gw.channel`) над `Bridge`: слушатель сервера
регистрирует адрес и порт линка, клиент шлюза соединяется туда же — две стороны пары сокетов (`socket.socketpair()`),
по краю каждой — `SockConn` своей стороны. Адреса нет в регистре — отказ соединения, как у TCP без слушателя. Сборка
слотов в стенде ролей получает транспорт без соединений (`tests5/roles/_make.py`, `Quiet`); стенд подменяет сборку
до сборки роли, и записанная сборка зовёт подменённую — транспорт стенда заменяет названный. Долгие задачи модулей
(слушатель канала, сессия шлюза) стенд запускает сам и только на время `sessions()`: такты планировщика стенд, как и
у одной роли, зовёт руками.

Шлюзов в паре — один или два (`gateways`): у каждого своя модель хоста, каталог, сокет и бот со своим токеном
(`bot.GW_TOKENS`); `Pair.gateway` — первый. Имя хоста — одно на роль: сервер называет себя `server_host` и в замере
ресурсов, и шлюзам разделом документа (порт `names` сборки слотов), шлюз — `gateway_host`. Выход из `pair()` после
тела без ошибки — провал, если хоть одна роль звала операцию службы хоста, на которую у модели нет ответа
(`Agent.unanswered`): потоки сессий и такты глотают отказ широким `except`, и иначе пробел модели не виден.

У каждого шлюза — установщик его хоста (`Pair.installers`, метки — в каталоге данных его роли); `Pair.restart` —
служба хоста перезапустила роль шлюза над той же базой. Паузы долгой задачи обновления шлюза (`gw.upd.run`) — с
тем же потолком стенда, что паузы канала: событие остановки будит её сразу, как у настоящей паузы.
"""
from __future__ import annotations

import contextlib
import dataclasses
import functools
import ipaddress
import os
import queue
import socket
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, Mapping, Sequence

import pytest

from awgbot.agent.gw.channel import build as gwchannel_build
from awgbot.agent.gw.channel import transport as gw_transport
from awgbot.agent.gw.upd import build as gwupd_build
from awgbot.agent.gw.mon import build as mon_build
from awgbot.agent.health import build as health_build
from awgbot.agent.slots import build as slots_build
from awgbot.agent.slots.channel import transport as srv_transport
from tests5.kit import FakeClock

from .agent import ZONE, Agent, down, restart as agent_restart, up
from .bot import GW_TOKENS, TOKEN, StandBot, connect
from .host import AFTER_START, ServerHost
from .host_gw import HOST, GatewayHost
from .host_gw_update import Installer
from .host_wire import Wires, connect as wire_up
from .shots import Stand
from .world import World
from .world_gw import SERVER, STARTS_UNMODELED as GW_STARTS

STOP_S = 5.0                         # предел остановки долгой задачи модуля после `stop`, с
PAUSE_CAP_S = 0.05                   # потолок паузы переподключения канала шлюза: срок стенда вместо 5 с ±40 %


class _Listener:
    """Слушатель канала сервера на адресе линка: соединения шлюза приходят очередью."""

    def __init__(self, bridge: Bridge, key: tuple[str, int]) -> None:
        self._bridge = bridge
        self._key = key
        self._q: queue.Queue[srv_transport.Conn | None] = queue.Queue()

    def offer(self, conn: srv_transport.Conn) -> None:
        self._q.put(conn)

    def accept(self, timeout_s: float) -> srv_transport.Conn | None:
        try:
            return self._q.get(timeout=timeout_s)
        except queue.Empty:
            return None

    def close(self) -> None:
        self._bridge.drop(self._key, self)
        self._q.put(None)                         # ждущий `accept` просыпается сразу


def _other(addr: str) -> str:
    """Второй адрес /30 линка: сервер слушает свой, шлюз приходит со своего."""
    net = ipaddress.ip_network(f"{addr}/30", strict=False)
    return next((str(h) for h in net.hosts() if str(h) != addr), addr)


@dataclass
class Bridge:
    """Канал линка в памяти: `listen` — шов сервера (`slots.channel.transport.Transport`), `connect` — шов шлюза
    (`gw.channel.transport.Transport`). `dialed` — куда шлюз соединялся (адрес, порт), по порядку."""
    _open: dict[tuple[str, int], _Listener] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    dialed: list[tuple[str, int]] = field(default_factory=list)

    def listen(self, addr: str, port: int) -> _Listener:
        key = (addr, int(port))
        with self._lock:
            if key in self._open:
                raise OSError(f"адрес {addr}:{port} уже слушают")
            lis = self._open[key] = _Listener(self, key)
        return lis

    def drop(self, key: tuple[str, int], lis: _Listener) -> None:
        with self._lock:
            if self._open.get(key) is lis:
                del self._open[key]

    def connect(self, addr: str, port: int, timeout_s: float) -> gw_transport.Conn:
        key = (addr, int(port))
        with self._lock:
            self.dialed.append(key)
            lis = self._open.get(key)
        if lis is None:
            raise ConnectionRefusedError(f"{addr}:{port} никто не слушает")
        mine, theirs = socket.socketpair()
        lis.offer(srv_transport.SockConn(theirs, local=addr, peer=_other(addr)))
        return gw_transport.SockConn(mine)

    def listening(self) -> list[tuple[str, int]]:
        with self._lock:
            return sorted(self._open)


def _through(monkeypatch: pytest.MonkeyPatch, module: Any, **swap: Any) -> None:
    """Сборка модуля с портами стенда `swap` вместо названных ролью (и вместо подменённых стендом ролей)."""
    real = module.build

    def build(*args: Any, **kw: Any) -> Any:
        kw.update(swap)
        return real(*args, **kw)
    monkeypatch.setattr(module, "build", build)


@dataclass(frozen=True)
class Names:
    """Порт `names` сборки слотов: имя сервера — имя роли стенда; сети у стенда нет — разрешение имени не
    отвечает (`OSError`), как DNS, который не ответил."""
    host: str

    def resolve(self, name: str) -> list[str]:
        raise OSError(f"{name}: сети у стенда нет")

    def hostname(self) -> str:
        return self.host


def _pause(event: threading.Event, timeout_s: float) -> bool:
    """Пауза канала шлюза с потолком стенда: событие будит сразу, как у настоящей паузы."""
    return event.wait(min(timeout_s, PAUSE_CAP_S))


def _named(monkeypatch: pytest.MonkeyPatch, health: Any, mon: Any, hostname: str,
           dial: Callable[..., Any] | None = None) -> None:
    """Имя хоста замера ресурсов (и железа монитора шлюза с его набором номера) для роли, которая собирается
    следующей: сборки зовутся при подъёме роли, поэтому подмена до каждого `up` — своя для каждой роли."""
    monkeypatch.setattr(health_build, "build", functools.partial(health, hostname=lambda: hostname))
    if dial is not None:
        monkeypatch.setattr(mon_build, "build", functools.partial(mon, dial=dial, hostname=lambda: hostname))


@dataclass
class Pair:
    server: Stand
    gateways: list[Stand]
    bridge: Bridge
    clock: FakeClock
    dirs: list[Path] = field(default_factory=list)          # каталоги ролей: сервер, затем шлюзы
    wires: dict[int, Wires] = field(default_factory=dict)   # провода шлюза пары (по его номеру) до сервера
    installers: list[Installer] = field(default_factory=list)   # установщики хостов шлюзов (по номеру шлюза)
    rename: Callable[[int], None] | None = None   # имя хоста сборок замера — шлюза с этим номером

    @property
    def gateway(self) -> Stand:
        return self.gateways[0]

    def now(self) -> int:
        """Часы мира секундами эпохи — момент рукопожатия провода."""
        return int(self.clock.now().timestamp())

    def wire(self, gateway: int, iface: str) -> Wires:
        """Провода шлюза `gateway` до сервера по линку слота `iface`: с этого момента обе модели хоста читают
        рукопожатие линка и аплинка с них. Линк слота сервер заводит командой подключения — провод кладёт мир
        между командой и её вводом на шлюзе."""
        server: Any = self.server.agent.model
        model: Any = self.gateways[gateway].agent.model          # модель хоста шлюза в поле общей формы агента
        found = self.wires[gateway] = wire_up(server, model, iface, self.now)
        return found

    async def rebot(self, gateway: int) -> StandBot:
        """Служба хоста перезапустила часть бота шлюза `gateway`: прежнее соединение бота закрыто, новое открыто
        тем же токеном — по нему агент шлюза узнаёт итог положенного токена. Мир шлюза — над новым соединением."""
        old = self.gateways[gateway]
        await old.bot.close()
        bot = await connect(old.agent.path, self.dirs[gateway + 1], self.clock, token=old.bot.token)
        # тот же мир над новым соединением: счёт ключей действий продолжается, иначе повтор ключа вернул бы
        # прежний ответ вместо нового действия
        self.gateways[gateway] = Stand(old.agent, bot, dataclasses.replace(old.world, link=bot.link))
        return bot

    async def restart(self, gateway: int, *, stopped: Callable[[], None] | None = None) -> Stand:
        """Служба хоста перезапустила роль шлюза `gateway` (и часть его бота): тот же каталог, база, модель хоста,
        провода и токен бота. `stopped` — что случилось на хосте, пока роли не было. Сессии должны быть закрыты:
        долгие задачи нового процесса запускает следующий `sessions()`."""
        old = self.gateways[gateway]
        await old.bot.close()
        if self.rename is not None:
            self.rename(gateway)
        agent = await agent_restart(old.agent, stopped=stopped)
        self.installers[gateway].attach(agent.host)
        bot = await connect(agent.path, self.dirs[gateway + 1], self.clock, token=old.bot.token)
        # тот же мир над новым процессом: счёт ключей действий продолжается (см. `rebot`)
        self.gateways[gateway] = Stand(agent, bot, dataclasses.replace(old.world, agent=agent, link=bot.link))
        return self.gateways[gateway]

    def stands(self) -> list[Stand]:
        return [self.server, *self.gateways]

    @contextlib.contextmanager
    def sessions(self, names: tuple[str, ...] = ("slots.channel", "gw.channel.session")) -> Iterator[None]:
        """Долгие задачи `names` всех ролей — каждая в своём потоке до выхода из блока."""
        stop = threading.Event()
        threads = [threading.Thread(target=t.run, args=(stop,), name=t.name, daemon=True)
                   for s in self.stands() for m in s.agent.rig.assembled.modules
                   for t in m.tasks if t.name in names]
        missing = sorted(set(names) - {t.name for t in threads})
        assert not missing, f"долгих задач нет у ролей стенда: {missing}"
        for t in threads:
            t.start()
        try:
            yield
        finally:
            stop.set()
            for t in threads:
                t.join(STOP_S)
            alive = [t.name for t in threads if t.is_alive()]
            assert not alive, f"долгие задачи не остановились за {STOP_S} с: {alive}"

    def unanswered(self) -> dict[str, list[str]]:
        """Операции службы хоста без ответа модели — по ролям (`server`, `gateway1`, …); пусто — пробелов нет."""
        named = {"server": self.server, **{f"gateway{i + 1}": g for i, g in enumerate(self.gateways)}}
        return {name: got for name, s in named.items() if (got := s.agent.unanswered())}


def _sub(base: str | Path, name: str) -> Path:
    path = Path(base) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextlib.asynccontextmanager
async def pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *, server: ServerHost | None = None,
               gateway: GatewayHost | Sequence[GatewayHost] | None = None, gateways: int = 1, zone: str = ZONE,
               server_host: str = SERVER, gateway_host: str = HOST,
               nets: Mapping[str, Any] | None = None,
               gateway_nets: Mapping[str, Any] | None = None) -> AsyncIterator[Pair]:
    """Сервер и `gateways` шлюзов (1 или 2) на общих часах, канал линка — `Bridge`, бот у каждой роли; мир
    каждой — над соединением её бота. `gateway` — модель хоста шлюза (при двух — по одной на шлюз).
    `nets` — сетевые порты сборок сервера по имени модуля (`updates` — выпуски на GitHub), `gateway_nets` — то же
    у шлюзов."""
    assert gateways in (1, 2), f"шлюзов в паре — один или два, не {gateways}"
    models = _gateway_models(gateway, gateways)
    clock = FakeClock()
    bridge = Bridge()
    _through(monkeypatch, slots_build, transport=bridge, names=Names(server_host))
    _through(monkeypatch, gwchannel_build, transport=bridge, wait=_pause)
    _through(monkeypatch, gwupd_build, wait=_pause)
    health, mon = health_build.build, mon_build.build
    dirs = [_sub(tmp_path, "server")] + [_sub(tmp_path, f"gateway{i or ''}") for i in range(gateways)]
    socks = [_sub(sockdir, "s")] + [_sub(sockdir, f"g{i or ''}") for i in range(gateways)]
    agents: list[Agent] = []
    bots: list[StandBot] = []
    made: Pair | None = None
    installers = [Installer(folder / "data") for folder in dirs[1:]]

    def rename(i: int) -> None:
        _named(monkeypatch, health, mon, gateway_host, dial=models[i].dial)
    try:
        _named(monkeypatch, health, mon, server_host)
        agents.append(await up(dirs[0], monkeypatch, str(socks[0]), role="server", clock=clock,
                               model=server, zone=zone, nets=nets))
        for op, method in AFTER_START.items():      # слотам сопряжения нужны факты, которых старт роли не ждёт
            agents[0].host.answer_with(op, getattr(agents[0].model, method))
        for i, (model, folder, sock) in enumerate(zip(models, dirs[1:], socks[1:])):
            rename(i)
            found: Any = model                              # модель хоста той же формы, что у сервера
            agents.append(await up(folder, monkeypatch, str(sock), role="gateway", clock=clock,
                                   model=found, zone=zone, unmodeled=GW_STARTS, nets=gateway_nets))
            installers[i].attach(agents[-1].host)
        for agent, folder, token in zip(agents, dirs, (TOKEN, *GW_TOKENS)):
            bots.append(await connect(agent.path, folder, clock, token=token))
        stands = [Stand(a, b, World(a, b.link, clock)) for a, b in zip(agents, bots)]
        made = Pair(stands[0], stands[1:], bridge, clock, dirs, installers=installers, rename=rename)
        yield made
        missed = made.unanswered()
        assert not missed, f"операции службы хоста без ответа модели стенда: {missed}"
    finally:
        if made is not None:            # бот и роль шлюза могли смениться: закрываются нынешние
            bots = [s.bot for s in made.stands()]
            agents = [s.agent for s in made.stands()]
        for b in bots:
            await b.close()
        for a in agents:
            await down(a)


def _gateway_models(given: GatewayHost | Sequence[GatewayHost] | None, count: int) -> list[GatewayHost]:
    if given is None:                   # шлюз пары до подключения: аплинка и метки выпуска нет до постановок
        return [GatewayHost(joined=False) for _ in range(count)]
    found = [given] if isinstance(given, GatewayHost) else list(given)
    assert len(found) == count, f"моделей хоста шлюза {len(found)}, шлюзов {count}"
    return found


def tick(stand: Stand, job: str) -> Any:
    """Такт модуля роли руками (`<модуль>.<такт>` планировщика): время двигает мир стенда, а не планировщик."""
    for m in stand.agent.rig.assembled.modules:
        for j in m.jobs:
            if j.name == job:
                fn: Callable[[], Any] = j.run
                return fn()
    raise AssertionError(f"такта {job} у роли нет")


__all__ = ["Bridge", "Names", "PAUSE_CAP_S", "Pair", "STOP_S", "pair", "tick"]
