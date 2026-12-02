"""Выпуски на GitHub для ролей стенда — порт `net` сборки `updates` (`updates/_net.py`, `Net.get`), без
`urlopen`: список выпусков, описание выпуска, архив поставки и его подпись по адресам вложений. Сервер и шлюзы
ходят к одному GitHub: тот же `Releases` — в `nets` и `gateway_nets` пары.

    releases = Releases()                      # пусто: ни одного выпуска, шлюз ставится из набора своей версии
    async with pair(…, nets={"updates": releases}) as p:
        …                                      # подключение шлюза
        await fleet(p, releases)               # выпуск появился на GitHub позже, ход начат, команда ушла шлюзу

Описание выпуска — та форма, что читает модуль (`updates/github/meta.py`): линия совместимости — линия поставки
стенда (`kit/agent.LINE`), выпуск адресован серверу и шлюзам с любой версии, поколение AmneziaWG 1. Хэш вложения —
настоящий хэш его байтов: описание с чужим хэшем модуль не читает. Архив несёт свою версию первой строкой —
её читает установщик хоста (`kit/host_gw_update.py`); подпись — заглушка: ключей подписи в поставке стенда нет.

Ступень шлюза (`staged`) — долгая задача обновления шлюза идёт в сессиях (`RUN`): проверки, ступень, установщик
принял поставку. Удачная ступень (`installed`) — установщик поставил её и перезапустил роль шлюза на поставленном
выпуске; «готово» шлюз отвечает в следующих сессиях, когда новый процесс отметился и сторож снят. Итог сторожа
(`rolled_back`) — роль шлюза перезапущена над той же базой, сторож вернул прежнюю. Откат набора (`reverting`) —
шаг сервера не удался (юнит установщика сервера не запускается), такты набора сервера начали откат, и шлюз,
сделавший шаг, получил команду вернуться и отдал откат установщику своего хоста.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any

from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates import model as updates_model
from awgbot.agent.updates._net import Reply
from awgbot.agent.updates.github import meta as release_meta

from .agent import LINE, VERSION
from .host_gw_update import archive
from .pair import Pair
from .world_pair import until, until_async

REPO = str(updates_model.REPO.default)
ASSET = str(updates_model.ASSET.default)
META = str(updates_model.META_ASSET.default)
API = "https://api.github.com"
TARGET = "1.3.0"                       # новый выпуск эталонов обновления
# долгие задачи сессий с ходом набора: канал обеих сторон и обновление шлюза по команде сервера
RUN = ("slots.channel", "gw.channel.session", "gw.upd.run")


class Releases:
    """Выпуски репозитория проекта на GitHub. `publish(...)` — выпуски появились; `asked` — адреса запросов по
    порядку."""

    def __init__(self) -> None:
        self.releases: list[dict[str, Any]] = []
        self.blobs: dict[str, bytes] = {}
        self.asked: list[str] = []
        self._n = 0

    def publish(self, *versions: str, gateway: bool = True) -> None:
        """Выпуски `v<версия>` с описанием, архивом и подписью; `gateway=False` — выпуски не для шлюзов."""
        for version in versions:
            tag = "v" + version
            roles: dict[str, Any] = {"main": {"requires": "0.0.0"}}
            if gateway:
                roles["gw"] = {"requires": "0.0.0"}
            doc = {"schema": release_meta.SCHEMA, "version": version, "awg_gen": 1, "roles": roles,
                   "compat_floor": LINE}
            assets = [self._asset(tag, ASSET, archive(version)),
                      self._asset(tag, ASSET + ".sig", f"DUMMY signature {tag}".encode()),
                      self._asset(tag, META, json.dumps(doc).encode())]
            self.releases.append({"tag_name": tag, "name": tag, "body": f"DUMMY changes {tag}", "draft": False,
                                  "prerelease": False, "assets": assets})

    def get(self, url: str, accept: str) -> Reply:
        self.asked.append(url)
        if url in self.blobs:
            return Reply(body=self.blobs[url])
        assert url.startswith(f"{API}/repos/{REPO}/releases?"), f"запрос к GitHub, которого стенд не знает: {url}"
        return Reply(body=json.dumps(list(reversed(self.releases))).encode())       # новые — первыми, как GitHub

    def _asset(self, tag: str, name: str, data: bytes) -> dict[str, Any]:
        self._n += 1
        url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
        self.blobs[url] = data
        return {"name": name, "url": f"{API}/repos/{REPO}/releases/assets/{self._n}", "browser_download_url": url,
                "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest()}


async def fleet(p: Pair, releases: Releases, *, gateway: int | None = 0, version: str = TARGET) -> None:
    """На GitHub вышел `version` (рядом — выпуск поставки стенда: сервер и шлюзы на сборке из выпуска);
    администратор сервера проверил обновления и начал ход набора к нему, такт набора отдал команду первому шлюзу
    хода. `gateway` — шлюз пары, который её получает: ждать, пока он примет команду (`gw.upd` в проверках);
    `None` — не ждать. Нужно `p.sessions()`: команда идёт шлюзу словом канала."""
    releases.publish(VERSION, version)
    w = p.server.world
    await w.wire(w.admin, updates_api.Api, "updates", "check")
    await w.wire(w.admin, updates_api.Api, "updates", "fleet_start", "v" + version)
    await asyncio.to_thread(p.server.agent.tick, "updates.fleet")      # такт в своём потоке, как у планировщика
    if gateway is not None:
        upd = p.gateways[gateway].agent.api("gw.upd")
        await until(f"шлюз {gateway} принял команду обновления", lambda: upd.state().state == "checking")


async def staged(p: Pair, gateway: int = 0) -> None:
    """Шлюз `gateway` прошёл проверки команды и отдал ступень установщику своего хоста: установка идёт, команда —
    в установке. Нужно `p.sessions(RUN)`."""
    upd = p.gateways[gateway].agent.api("gw.upd")
    installer = p.installers[gateway]
    await until(f"шлюз {gateway} отдал ступень установщику",
                lambda: installer.busy and upd.state().state == "applying")


async def stepping(p: Pair) -> int:
    """Какой шлюз пары первым в ходе отдал ступень установщику (порядок хода решает сервер). Нужно
    `p.sessions(RUN)`. Ответ — номер шлюза пары."""
    def first() -> int | None:
        return next((i for i, one in enumerate(p.installers) if one.busy), None)
    await until("шлюз хода отдал ступень установщику", lambda: first() is not None)
    got = first()
    assert got is not None
    await staged(p, got)
    return got


async def installed(p: Pair, gateway: int = 0) -> None:
    """Установщик поставил ступень шлюза `gateway` и перезапустил роль на поставленном выпуске: процесс — новый над
    той же базой, сторож взведён до его отметки жизни. Сессии должны быть закрыты."""
    await p.restart(gateway, stopped=p.installers[gateway].installed)


async def reverting(p: Pair, gateway: int = 0) -> None:
    """Шаг сервера не удался: такты набора сервера (каждый в своём потоке, как у планировщика) начали откат набора
    и отдали его шлюзу `gateway`, сделавшему шаг, — шлюз отдал откат установщику своего хоста, прежнее
    возвращается. Неудачу шага мир задаёт до вызова (`p.server_installer.spawn = False` — юнит установщика сервера
    не запускается). Нужно `p.sessions(RUN)`."""
    upd = p.gateways[gateway].agent.api("gw.upd")
    installer = p.installers[gateway]

    async def handed() -> bool:
        await asyncio.to_thread(p.server.agent.tick, "updates.fleet")
        return bool(installer.reverts) and upd.state().state == "reverting"
    await until_async(f"шлюз {gateway} отдал откат набора установщику", handed)


async def rolled_back(p: Pair, gateway: int = 0) -> None:
    """Установщик перезапустил роль шлюза `gateway` на новой версии, новый процесс за окно сторожа не отметился —
    сторож вернул прежнюю (`VERSION`) и перезапустил роль снова: метка отката в каталоге данных, процесс — новый
    над той же базой на прежнем выпуске. Сессии должны быть закрыты."""
    at = p.clock.now().isoformat(timespec="seconds")
    await p.restart(gateway, stopped=lambda: p.installers[gateway].rolled_back(VERSION, at))


async def answered(p: Pair, gateway: int = 0, state: str = "rolled_back") -> None:
    """Сервер получил ответ шлюза `gateway` о команде хода: шаг шлюза в наборе — `state`. Нужно `p.sessions(RUN)`."""
    slot = p.server.agent.api("slots").list()[gateway].id
    fleet_view = p.server.agent.api("updates")

    def got() -> bool:
        row = next((g for g in fleet_view.gateways() if int(g.slot) == int(slot)), None)
        return row is not None and row.step is not None and row.step.state == state
    await until(f"сервер получил ответ шлюза {gateway}: {state}", got)


__all__ = ["RUN", "TARGET", "Releases", "answered", "fleet", "installed", "reverting", "rolled_back", "staged",
           "stepping"]
