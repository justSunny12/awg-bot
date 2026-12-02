"""Главная администратора — эталоны 4.2.0 на стенде над собранной ролью сервера: хост и время работы, замер
ресурсов, доступ через шлюзы, «на связи», «истекают», «без профиля», трафик месяца, свежесть замера.

Цена ошибки: администратор не видит, что AWG лежит или диск кончается, считает «на связи» не тех, или ссылка
«обновлено … 🔄» показывает старый замер как свежий.
"""
from __future__ import annotations

import functools
from typing import Awaitable, Callable

import pytest

from awgbot.agent.health import build as health_build
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.shots import Shot, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World

Build = Callable[[World], Awaitable[None]]


def admin(*, people: bool = False, uptime: int = 3 * 86400) -> Build:
    async def build(w: World) -> None:
        await (A.people(w) if people else A.base(w))
        await A.finish(w, uptime=uptime)
    return build


SHOTS = (
    Shot("adm.main.rt_disabled", "admin", (start(""),), admin(), "главная: РФ-доступ выключен, шлюзов нет", me=ADMIN),
)


@pytest.fixture
def named_host(monkeypatch):
    """Имя машины замера — как у хоста эталонов (4.2.0: `socket.gethostname` подменой)."""
    monkeypatch.setattr(health_build, "build", functools.partial(health_build.build, hostname=lambda: A.HOST))


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_admin_main_is_what_he_saw_in_the_previous_version(shot, named_host, tmp_path, monkeypatch,
                                                                      sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})

