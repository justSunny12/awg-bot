"""Стенд и мир бота шлюза: роль шлюза над моделью хоста шлюза, бот на её сокете, администратор шлюза.

    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await admin(s.world)
        …                                  # шаги человека, как у стенда сервера

Имя сервера для показа — настройка `app.gateway.server_name` файлом части настроек до сборки (как пояс показа):
без канала и документа сервера другого источника имени нет. Проба выхода наружу монитора — подставной набор
номера (сеть стенду закрыта), имя машины железа и замера ресурсов — имя хоста эталонов.
"""
from __future__ import annotations

import contextlib
import functools
from pathlib import Path
from typing import Any, AsyncIterator

import pytest

from awgbot.agent.gw.mon import build as mon_build
from awgbot.agent.health import build as health_build
from awgbot.agent.identity.model import BindingRef
from tests5.kit import FakeClock

from .agent import ZONE, down, up
from .bot import connect
from .host_gw import HOST, GatewayHost
from .shots import Stand
from .world import ADMIN, World

SERVER = "awg-srv"                    # имя сервера эталонов 4.2.0
# шаги старта роли шлюза проходят все: чтение, на которое модель отвечает отказом службы хоста, шаг переживает;
# перечень только растёт с причиной — непрошедший шаг стенду провал
STARTS_UNMODELED: frozenset[str] = frozenset()


def _dial(host: str, port: int, timeout: float) -> None:
    """Проба выхода наружу удалась: настоящего соединения у стенда нет."""


@contextlib.asynccontextmanager
async def stand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *,
                model: GatewayHost | None = None, server: str = SERVER, zone: str = ZONE) -> AsyncIterator[Stand]:
    """Роль шлюза, слушатель, бот на нём и мир над тем же соединением."""
    conf = Path(tmp_path) / "etc" / "agent" / "gateways.yaml"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(f"gateway:\n  server_name: {server}\n", encoding="utf-8")
    monkeypatch.setattr(mon_build, "build", functools.partial(mon_build.build, dial=_dial, hostname=lambda: HOST))
    monkeypatch.setattr(health_build, "build", functools.partial(health_build.build, hostname=lambda: HOST))
    clock = FakeClock()
    found: Any = model if model is not None else GatewayHost()    # модель хоста той же формы, что у сервера
    agent = await up(tmp_path, monkeypatch, sockdir, role="gateway", clock=clock, model=found, zone=zone,
                     unmodeled=STARTS_UNMODELED)
    try:
        bot = await connect(agent.path, tmp_path, clock)
        try:
            yield Stand(agent, bot, World(agent, bot.link, clock))
        finally:
            await bot.close()
    finally:
        await down(agent)


async def admin(w: World, uid: int = ADMIN) -> None:
    """Администратор шлюза с аккаунтом Telegram `uid` (4.2.0: `config.ADMIN_ID` агента шлюза)."""
    w.admin = uid
    w.inner("identity").admin_put([BindingRef(provider="telegram", subject=str(uid), label="Admin", handle="")])


__all__ = ["SERVER", "STARTS_UNMODELED", "admin", "stand"]
