"""Стенд двух ролей: сервер и шлюз (один или два) — каждая роль в своём процессе со своей моделью хоста у мира,
общими часами мира и каналом линка через каталог сокетов; у каждой роли — свой бот на её сокете.

    async with pair(tmp_path, monkeypatch, sockdir) as p:
        await world_admin.admin(p.server.world)      # администратор сервера
        await world_gw.admin(p.gateway.world)        # администратор шлюза
        with p.sessions():                            # слушатель канала сервера и сессия шлюза — в процессах ролей
            …

Роль — процесс `remote.RemoteAgent`: выпуск процесса ставится заданием запуска до сборки роли и живёт с процессом,
служба хоста — настоящим клиентом по сокету службы хоста мира (`HostSide`: модель, её журнал пробелов, установщик),
часы — файл часов мира (`clockfile`), канал линка — каталог сокетов (`link.LinkDir`): слушатель слотов сервера
связывает файл адреса линка, клиент шлюза соединяется с ним; файла нет — отказ соединения, как у TCP без слушателя.
Миры, провода и боты остаются в процессе тестов: лицо агента (`api`, `model`, `host`, `path`, `clock`, `tick`, `tasks`,
`terminal`, `acts`, `unanswered`) у роли за границей то же, что у роли в процессе. Долгие задачи модулей (слушатель
канала, сессия шлюза) идут только на время `sessions()`; такты планировщика мир зовёт руками.

Шлюзов в паре — один или два (`gateways`): у каждого своя модель хоста, каталог, сокет и бот со своим токеном
(`bot.GW_TOKENS`); `Pair.gateway` — первый. Имя хоста — одно на роль: сервер называет себя `server_host` и в замере
ресурсов, и шлюзам разделом документа (порт `names` сборки слотов), шлюз — `gateway_host`. Выход из `pair()` после
тела без ошибки — провал, если хоть одна роль звала операцию службы хоста, на которую у модели нет ответа
(`unanswered`): потоки сессий и такты глотают отказ широким `except`, и иначе пробел модели не виден.

У каждого шлюза — установщик его хоста (`Pair.installers`, метки — в каталоге данных его роли), у сервера — тем же
классом (`Pair.server_installer`): служба хоста стенда живёт дольше процесса роли, поэтому установщик к ней
подключается один раз. `Pair.restart` — служба хоста перезапустила
роль шлюза над той же базой на версии, которую называет установщик (что стоит на хосте после его итога).
"""
from __future__ import annotations

import contextlib
import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, Mapping, Sequence, cast

import pytest

from awgbot.proto import release as own_release

from .agent import LINE, VERSION, ZONE
from .bot import GW_TOKENS, TOKEN, StandBot, connect
from .clockfile import WorldClock
from .host import AFTER_START, ServerHost
from .host_gw import HOST, GatewayHost
from .host_gw_update import Installer
from .host_wire import Wires, connect as wire_up
from .link import LinkDir
from .remote import RemoteAgent, launch
from .shots import Stand
from .world import World
from .world_gw import SERVER, STARTS_UNMODELED as GW_STARTS


@dataclass
class Pair:
    server: Stand
    gateways: list[Stand]
    links: LinkDir                                          # канал линка: файлы адресов, которые слушают роли
    clock: WorldClock
    dirs: list[Path] = field(default_factory=list)          # каталоги ролей: сервер, затем шлюзы
    wires: dict[int, Wires] = field(default_factory=dict)   # провода шлюза пары (по его номеру) до сервера
    installers: list[Installer] = field(default_factory=list)   # установщики хостов шлюзов (по номеру шлюза)
    server_installer: Installer | None = None               # установщик хоста сервера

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
        провода и токен бота; выпуск нового процесса — тот, что стоит на хосте по слову установщика после
        `stopped` (что случилось на хосте, пока роли не было). Сессии должны быть закрыты: долгие задачи нового
        процесса запускает следующий `sessions()`."""
        old = self.gateways[gateway]
        await old.bot.close()
        installer = self.installers[gateway]
        agent = await _role(old).restart(lambda: installer.version, stopped=stopped)
        bot = await connect(agent.path, self.dirs[gateway + 1], self.clock, token=old.bot.token)
        # тот же мир над новым процессом: счёт ключей действий продолжается (см. `rebot`)
        self.gateways[gateway] = Stand(_face(agent), bot,
                                       dataclasses.replace(old.world, agent=_face(agent), link=bot.link))
        return self.gateways[gateway]

    def stands(self) -> list[Stand]:
        return [self.server, *self.gateways]

    @contextlib.contextmanager
    def sessions(self, names: tuple[str, ...] = ("slots.channel", "gw.channel.session"), *,
                 gateways: Sequence[int] | None = None) -> Iterator[None]:
        """Долгие задачи `names` всех ролей — каждая в своём потоке процесса роли до выхода из блока. Остановка — в
        обратном порядке подъёма (сначала шлюзы); не остановилась за срок — провал. `gateways` — только у этих
        шлюзов пары (сервер — всегда): прочие шлюзы с сервером не на связи."""
        picked = range(len(self.gateways)) if gateways is None else gateways
        with contextlib.ExitStack() as running:
            found: set[str] = set()
            for s in [self.server, *(self.gateways[i] for i in picked)]:
                found.update(running.enter_context(s.agent.tasks(names)))
            missing = sorted(set(names) - found)
            assert not missing, f"долгих задач нет у ролей стенда: {missing}"
            yield

    def unanswered(self) -> dict[str, list[str]]:
        """Операции службы хоста без ответа модели — по ролям (`server`, `gateway1`, …); пусто — пробелов нет."""
        named = {"server": self.server, **{f"gateway{i + 1}": g for i, g in enumerate(self.gateways)}}
        return {name: got for name, s in named.items() if (got := s.agent.unanswered())}


def _sub(base: str | Path, name: str) -> Path:
    path = Path(base) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _face(agent: RemoteAgent) -> Any:
    """Лицо агента роли в своём процессе для стенда и мира: то же, что у роли в процессе тестов."""
    return agent


def _role(stand: Stand) -> RemoteAgent:
    return cast(RemoteAgent, stand.agent)


@contextlib.asynccontextmanager
async def pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *, server: ServerHost | None = None,
               gateway: GatewayHost | Sequence[GatewayHost] | None = None, gateways: int = 1, zone: str = ZONE,
               server_host: str = SERVER, gateway_host: str = HOST,
               nets: Mapping[str, Any] | None = None,
               gateway_nets: Mapping[str, Any] | None = None) -> AsyncIterator[Pair]:
    """Сервер и `gateways` шлюзов (1 или 2) — каждый в своём процессе — на общих часах мира, канал линка — каталог
    сокетов, бот у каждой роли; мир каждой — над соединением её бота. `gateway` — модель хоста шлюза (при двух — по
    одной на шлюз). `nets` — сетевые порты сборок сервера по имени модуля (`updates` — выпуски на GitHub),
    `gateway_nets` — то же у шлюзов."""
    assert gateways in (1, 2), f"шлюзов в паре — один или два, не {gateways}"
    models = _gateway_models(gateway, gateways)
    # боты — в процессе тестов: выпуск и линия поставки стенда у них те же, что у ролей при подъёме
    monkeypatch.setattr(own_release, "VERSION", VERSION)
    monkeypatch.setattr(own_release, "LINE", LINE)
    clock = WorldClock(_sub(tmp_path, "world") / "now")
    links = LinkDir(Path(sockdir) / "l")                    # путь файла адреса короче предела AF_UNIX
    dirs = [_sub(tmp_path, "server")] + [_sub(tmp_path, f"gateway{i or ''}") for i in range(gateways)]
    socks = [_sub(sockdir, "s")] + [_sub(sockdir, f"g{i or ''}") for i in range(gateways)]
    installers = [Installer(folder / "data") for folder in dirs[1:]]
    server_installer = Installer(dirs[0] / "data")
    agents: list[RemoteAgent] = []
    bots: list[StandBot] = []
    made: Pair | None = None
    try:
        agents.append(await launch(dirs[0], str(socks[0]), role="server", name=server_host, clock=clock,
                                   links=links.path, model=server, nets=nets, zone=zone))
        for op, method in AFTER_START.items():      # слотам сопряжения нужны факты, которых старт роли не ждёт
            agents[0].host.answer_with(op, getattr(agents[0].model, method))
        server_installer.attach(agents[0].host)
        for model, folder, sock, installer in zip(models, dirs[1:], socks[1:], installers):
            agents.append(await launch(folder, str(sock), role="gateway", name=gateway_host, clock=clock,
                                       links=links.path, model=model, nets=gateway_nets, zone=zone,
                                       unmodeled=GW_STARTS, version=installer.version))
            installer.attach(agents[-1].host)
        for agent, folder, token in zip(agents, dirs, (TOKEN, *GW_TOKENS)):
            bots.append(await connect(agent.path, folder, clock, token=token))
        stands = [Stand(_face(a), b, World(_face(a), b.link, clock)) for a, b in zip(agents, bots)]
        made = Pair(stands[0], stands[1:], links, clock, dirs, installers=installers,
                    server_installer=server_installer)
        yield made
        missed = made.unanswered()
        assert not missed, f"операции службы хоста без ответа модели стенда: {missed}"
    finally:
        if made is not None:            # бот и роль шлюза могли смениться: закрываются нынешние
            bots = [s.bot for s in made.stands()]
            agents = [_role(s) for s in made.stands()]
        for b in bots:
            await b.close()
        await _down(agents)


async def _down(agents: Sequence[RemoteAgent]) -> None:
    """Остановить все роли; провал одной не оставляет живыми прочие — первый провал после остановки всех."""
    failed: list[BaseException] = []
    for a in agents:
        try:
            await a.down()
        except BaseException as exc:  # noqa: BLE001 — сначала остановить всех, провал — после
            failed.append(exc)
    if failed:
        raise failed[0]


def _gateway_models(given: GatewayHost | Sequence[GatewayHost] | None, count: int) -> list[GatewayHost]:
    if given is None:                   # шлюз пары до подключения: аплинка и метки выпуска нет до постановок
        return [GatewayHost(joined=False) for _ in range(count)]
    found = [given] if isinstance(given, GatewayHost) else list(given)
    assert len(found) == count, f"моделей хоста шлюза {len(found)}, шлюзов {count}"
    return found


__all__ = ["Pair", "pair"]
