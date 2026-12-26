"""«🚀 Развернуть» и «▶️ Переключить трафик на …?» администратора — эталоны. Развёртывание — на стенде роли сервера: нажатие,
сообщение хода под списком шлюзов, исход такта развёртывания правкой того же сообщения — удача и отказ шага установки
пакета. Переключение — на стенде двух ролей (два шлюза подключены сопряжением, первый несёт трафик): вопрос над карточкой
резерва и над списком шлюзов, вопрос о молчащем резерве, «да» с карточки и со списка. Отказы и двойные нажатия —
поведением (`tests5/bot/gateways/test_acts.py`).

Цена ошибки: исход развёртывания приходит вторым сообщением, а ход висит «разворачиваю»; вопрос о молчащем шлюзе выглядит
как обычный; после переключения на экране остаётся вопрос.
"""
from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass

import pytest

from awgbot.agent.routing.model import MIN_AVAIL, WINDOW
from awgbot.core.model import Ran
from awgbot.core.route.model import Provisioned
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.host import ServerHost
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Step, WorldFn, call, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

OPEN = press("set:rt:open::")
PI4 = "Pi4"                                    # резерв эталонов: второе устройство администратора, слот 2
CARD = press("gws:card:2:")
FAIL = math.ceil(WINDOW.default * (100 - MIN_AVAIL.default) / 100)   # тактов без ответа до «не отвечает»


async def _deploy(w: World) -> None:
    # «Развернуть» принимает развёртывание, исход доводит такт модуля — в своём потоке, как у планировщика
    await asyncio.to_thread(w.agent.tick, "routing.provision")


DEPLOY = call("такт развёртывания", _deploy)


async def unprovisioned(w: World) -> None:
    """Установка без шлюзов, доступ не развёрнут."""
    await A.base(w)
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


@dataclass
class Refusing(ServerHost):
    """Хост, на котором шаг установки пакета развёртывания отказывает; текст системы — с разметкой, которую надо
    экранировать."""

    def route_provision_result(self, job: str) -> Provisioned:
        assert self.jobs.get(job) == "routeprov", job
        return Provisioned(step="apt", ran=Ran(end="refused", why="pkg_install",   # type: ignore[arg-type]
                                               text="E: Unable to locate package <dnsmasq-base>"))


async def _two(p: Pair, *, silent: bool) -> None:
    """Два шлюза: NASPi несёт трафик, Pi4 — резерв; `silent` — Pi4 перестал отвечать."""
    w = p.server.world
    await A.base(w)
    await A.routing(w)
    nas = await P.device(w, w.admin, A.ADM, A.GATEWAY)
    pi4 = await P.device(w, w.admin, A.ADM, PI4)
    await WP.join(p, 0, device=nas.id)
    await WP.join(p, 1, device=pi4.id)
    await WP.alive(p)
    if silent:
        await WP.fall(p, (1,), FAIL)
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


def _shot(sid: str, steps: tuple[Step, ...], ready: tuple[Step, ...], world: WorldFn | None = None, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world, title or catalog.load("admin")[sid][0], me=ADMIN, ready=(start(""), *ready))


# у 4.2.0 ход шёл в самом меню, отказа развёртывания эталона не было
ADDED = {"adm.rt.provision.going", "adm.rt.provision.failed"}
REMOVED = {
    # прежнее сообщение со словом «переключить» у шлюза, который уже несёт трафик: только всплывашка, экран не меняется —
    # tests5/bot/gateways/test_acts.py
    "adm.gw.switch_ask.active",
}
DO = press("set:rt:do:provision:")
# (снимок, хост)
ALONE: tuple[tuple[Shot, type[ServerHost]], ...] = (
    (_shot("adm.rt.provision.going", (DO,), (OPEN,), unprovisioned,
           title="развернуть: меню — список шлюзов, ход — сообщением под ним"), ServerHost),
    (_shot("adm.rt.provision.do", (DEPLOY,), (OPEN, DO), unprovisioned), ServerHost),
    (_shot("adm.rt.provision.failed", (DEPLOY,), (OPEN, DO), unprovisioned,
           title="развернуть: шаг установки пакета отказал"), Refusing),
)
SHOTS_ALONE = tuple(c[0] for c in ALONE)
# (снимок, резерв молчит)
PAIRED: tuple[tuple[Shot, bool], ...] = (
    (_shot("adm.gw.switch_ask", (press("gws:switch_ask:2:"),), (CARD,)), False),
    (_shot("adm.gw.switch_ask.down", (press("gws:switch_ask:2:"),), (CARD,)), True),
    (_shot("adm.gw.switch_yes", (press("gws:switch_yes:2:"),), (CARD, press("gws:switch_ask:2:"))), False),
    (_shot("adm.gw.switch_ask.list", (press("gws:switch_ask:2:l"),), (OPEN,)), False),
    (_shot("adm.gw.switch_yes.list", (press("gws:switch_yes:2:l"),), (OPEN, press("gws:switch_ask:2:l"))), False),
)
SHOTS = SHOTS_ALONE + tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("case", ALONE, ids=[c[0].id for c in ALONE])
async def test_the_deploy_is_what_the_admin_sees(case, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    shot, host = case
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone, model=host()) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_switch_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, silent = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, gateways=2,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await _two(p, silent=silent)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
