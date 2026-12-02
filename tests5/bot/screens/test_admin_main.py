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
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World

Build = Callable[[World], Awaitable[None]]


def admin(*, people: bool = False, routing: bool | None = None, uptime: int = 3 * 86400) -> Build:
    """Мир главной: `routing` — доступ через шлюзы развёрнут и включён (`True`) или выключен (`False`); `None` —
    не развёрнут."""
    async def build(w: World) -> None:
        await (A.people(w) if people else A.base(w))
        if routing is not None:
            await A.routing(w, enabled=routing)
        await A.finish(w, uptime=uptime)
    return build


SHOTS = (
    Shot("adm.main.rt_disabled", "admin", (start(""),), admin(routing=False), "главная: РФ-доступ выключен, шлюзов нет",
         me=ADMIN),
    Shot("adm.main.rf_zero", "admin", (start(""),), admin(routing=True),
         "главная: функция включена — «0 ГБ» РФ под нулевым трафиком, без ссылок", me=ADMIN),
)


@pytest.fixture
def named_host(monkeypatch):
    """Имя машины замера — как у хоста эталонов (4.2.0: `socket.gethostname` подменой)."""
    monkeypatch.setattr(health_build, "build", functools.partial(health_build.build, hostname=lambda: A.HOST))


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_admin_main_is_what_he_saw_in_the_previous_version(shot, named_host, tmp_path, monkeypatch,
                                                                      sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


def _seen(sid: str) -> str:
    return catalog.load("admin")[sid][1]


async def test_the_zone_of_the_stand_is_the_zone_of_the_shot(named_host, tmp_path, monkeypatch, sockdir):
    """Пояс показа задаёт снимок: та же главная в UTC — время замера на пять часов раньше, метка без смещения."""
    shot = Shot("adm.main.rt_disabled", "admin", (start(""),), admin(routing=False), SHOTS[0].title, me=ADMIN,
                zone="Etc/UTC")
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    assert block == _seen(shot.id).replace("15.09 12:00:00 (UTC+5)", "15.09 07:00:00 (UTC)")


async def test_steps_before_the_tape_bring_the_menu_the_shot_presses(named_host, tmp_path, monkeypatch, sockdir):
    """Меню, которое нажимает снимок, присылает сам бот шагом до ленты: в ленте только нажатие и правка."""
    shot = Shot("adm.main.rt_disabled", "admin", (press("m:main"),), admin(routing=False), SHOTS[0].title, me=ADMIN,
                ready=(start(""),))
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    seen = _seen(shot.id)
    head, body = seen.split("> /start\n+ send #2\n")
    assert block == head + "> press m:main\n~ (пустой ответ)\n= edit #1\n" + body

