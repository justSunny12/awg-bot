"""Выпуски на GitHub для сервера стенда — порт `net` сборки `updates` (`updates/_net.py`, `Net.get`), без
`urlopen`: список выпусков, описание выпуска, архив поставки и его подпись по адресам вложений.

    releases = Releases()                      # пусто: ни одного выпуска, шлюз ставится из набора своей версии
    async with pair(…, nets={"updates": releases}) as p:
        …                                      # подключение шлюза
        await fleet(p, releases)               # выпуск появился на GitHub позже, ход начат, команда ушла шлюзу

Описание выпуска — та форма, что читает модуль (`updates/github/meta.py`): линия совместимости — линия поставки
стенда (`kit/agent.LINE`), выпуск адресован серверу и шлюзам с любой версии, поколение AmneziaWG 1. Хэш вложения —
настоящий хэш его байтов: описание с чужим хэшем модуль не читает. Архив и подпись — заглушки: ход набора их не
качает, пока шлюз не поставит ступень.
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
from .pair import Pair, tick
from .world_pair import until

REPO = str(updates_model.REPO.default)
ASSET = str(updates_model.ASSET.default)
META = str(updates_model.META_ASSET.default)
API = "https://api.github.com"
TARGET = "1.3.0"                       # новый выпуск эталонов обновления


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
            assets = [self._asset(tag, ASSET, f"DUMMY archive {tag}".encode()),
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
    await asyncio.to_thread(tick, p.server, "updates.fleet")      # такт в своём потоке, как у планировщика
    if gateway is not None:
        upd = p.gateways[gateway].agent.api("gw.upd")
        await until(f"шлюз {gateway} принял команду обновления", lambda: upd.state().state == "checking")


__all__ = ["TARGET", "Releases", "fleet"]
