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
"""
from __future__ import annotations

import contextlib
import functools
import ipaddress
import os
import queue
import socket
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, Mapping

import pytest

from awgbot.agent.gw.channel import build as gwchannel_build
from awgbot.agent.gw.channel import transport as gw_transport
from awgbot.agent.gw.mon import build as mon_build
from awgbot.agent.health import build as health_build
from awgbot.agent.kernel.wiring import Base
from awgbot.agent.slots import build as slots_build
from awgbot.agent.slots.channel import transport as srv_transport
from awgbot.proto import release as own_release
from tests5.kit import FakeClock

from .agent import ZONE, Agent, down, up
from .bot import StandBot, connect
from .host import ServerHost
from .host_gw import HOST, GatewayHost
from .shots import Stand
from .world import World
from .world_gw import SERVER, STARTS_UNMODELED as GW_STARTS

STOP_S = 5.0                         # предел остановки долгой задачи модуля после `stop`, с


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


def _through(monkeypatch: pytest.MonkeyPatch, module: Any, transport: Any) -> None:
    """Сборка модуля с транспортом стенда вместо названного ролью (и вместо подменённого стендом ролей)."""
    real = module.build

    def build(*args: Any, **kw: Any) -> Any:
        kw["transport"] = transport
        return real(*args, **kw)
    monkeypatch.setattr(module, "build", build)


def _gateway_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """Имя хоста замера ресурсов — эталонное у роли шлюза; у сервера — как у стенда одной роли."""
    real = health_build.build

    def build(base: Base, **kw: Any) -> Any:
        if base.role == "gateway":
            kw["hostname"] = lambda: HOST
        return real(base, **kw)
    monkeypatch.setattr(health_build, "build", build)


@dataclass
class Pair:
    server: Stand
    gateway: Stand
    bridge: Bridge
    clock: FakeClock

    @contextlib.contextmanager
    def sessions(self, names: tuple[str, ...] = ("slots.channel", "gw.channel.session")) -> Iterator[None]:
        """Долгие задачи `names` обеих ролей — каждая в своём потоке до выхода из блока."""
        stop = threading.Event()
        threads = [threading.Thread(target=t.run, args=(stop,), name=t.name, daemon=True)
                   for a in (self.server.agent, self.gateway.agent) for m in a.rig.assembled.modules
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


def _sub(base: str | Path, name: str) -> Path:
    path = Path(base) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextlib.asynccontextmanager
async def pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *, server: ServerHost | None = None,
               gateway: GatewayHost | None = None, zone: str = ZONE,
               server_name: str = SERVER, nets: Mapping[str, Any] | None = None) -> AsyncIterator[Pair]:
    """Обе роли на общих часах, канал линка — `Bridge`, бот у каждой роли; мир каждой — над соединением её бота.
    `nets` — сетевые порты сборок сервера по имени модуля (`updates` — выпуски на GitHub)."""
    clock = FakeClock()
    bridge = Bridge()
    # выпуск поставки обеих ролей — первый своей линии: дерево до выпуска носит номер прежней линии, а шлюз
    # сопряжения с сервером ниже своей линии не принимает
    monkeypatch.setattr(own_release, "VERSION", own_release.LINE)
    _through(monkeypatch, slots_build, bridge)
    _through(monkeypatch, gwchannel_build, bridge)
    _gateway_named(monkeypatch)
    gmodel = gateway if gateway is not None else GatewayHost()
    monkeypatch.setattr(mon_build, "build", functools.partial(mon_build.build, dial=gmodel.dial, hostname=lambda: HOST))
    srv_dir, gw_dir = _sub(tmp_path, "server"), _sub(tmp_path, "gateway")
    conf = gw_dir / "etc" / "agent" / "gateways.yaml"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(f"gateway:\n  server_name: {server_name}\n", encoding="utf-8")
    agents: list[Agent] = []
    bots: list[StandBot] = []
    try:
        agents.append(await up(srv_dir, monkeypatch, str(_sub(sockdir, "s")), role="server", clock=clock,
                               model=server, zone=zone, nets=nets))
        found: Any = gmodel                                 # модель хоста той же формы, что у сервера
        agents.append(await up(gw_dir, monkeypatch, str(_sub(sockdir, "g")), role="gateway", clock=clock,
                               model=found, zone=zone, unmodeled=GW_STARTS))
        for agent, folder in zip(agents, (srv_dir, gw_dir)):
            bots.append(await connect(agent.path, folder, clock))
        srv, gw = (Stand(a, b, World(a, b.link, clock)) for a, b in zip(agents, bots))
        yield Pair(srv, gw, bridge, clock)
    finally:
        for b in bots:
            await b.close()
        for a in agents:
            await down(a)


def tick(stand: Stand, job: str) -> Any:
    """Такт модуля роли руками (`<модуль>.<такт>` планировщика): время двигает мир стенда, а не планировщик."""
    for m in stand.agent.rig.assembled.modules:
        for j in m.jobs:
            if j.name == job:
                fn: Callable[[], Any] = j.run
                return fn()
    raise AssertionError(f"такта {job} у роли нет")


__all__ = ["Bridge", "Pair", "STOP_S", "pair", "tick"]
