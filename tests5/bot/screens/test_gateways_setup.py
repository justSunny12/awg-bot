"""«⚙️ Настройки шлюза» администратора — эталоны на стенде двух ролей: шлюз подключён сопряжением, экран, имя, подпись и
подсети вводом слоем, не принятое из подсетей со снимком хвоста, вопрос «снять?» в трёх видах и исход снятия. Подсети,
VPN за шлюзом и подпись мира пишет сам администратор операциями, как из чата.

Цена ошибки: администратор видит не ту подпись или не те подсети, что записаны; не принятая подсеть пропала молча;
вопрос о снятии не говорит, куда уйдёт трафик или что РФ-доступ выключится.
"""
from __future__ import annotations

import itertools
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.bot.store import snaps
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, call, press, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases

PairWorld = Callable[[Pair], Awaitable[None]]
NET = "192.168.1.0/24"
SERVICE = " ".join(f"10.241.{n}.0/24" for n in range(10))     # в служебном пространстве: не берётся ни одна
EDIT, EDIT2 = press("gws:edit:1:"), press("gws:edit:2:")
HERE = (start(""), EDIT)
NAME, LABEL, NETS = press("gws:name:1:"), press("gws:label:1:"), press("gws:lan_nets:1:")
SNAP = (*HERE, NETS, text(f"{NET} {SERVICE}"))


async def _base(p: Pair, count: int) -> None:
    """Администратор и `count` шлюзов («NASPi», «Pi4») сопряжением; при двух трафик несёт первый."""
    w = p.server.world
    await A.base(w)
    await A.routing(w)
    for n, name in enumerate((A.GATEWAY, "Pi4")[:count]):
        dev = await P.device(w, w.admin, A.ADM, name)
        await WP.join(p, n, device=dev.id)
    if count > 1:
        await WP.alive(p)
    await W.seen(w, w.admin, "Admin")


def gateways(count: int = 1, *, label: str = "", transit: bool = False) -> PairWorld:
    async def build(p: Pair) -> None:
        await _base(p, count)
        w = p.server.world
        if label:
            await w.wire(w.admin, slots_api.Api, "slots", "label", 1, label)
        if transit:
            await w.wire(w.admin, slots_api.Api, "slots", "lan_nets", 1, NET)
            await w.wire(w.admin, slots_api.Api, "slots", "lan_mode", 1, True)
            await WP.settled(p, 0, 1)
    return build


async def _gone(w: World) -> None:
    await w.wire(w.admin, slots_api.Api, "slots", "remove", 1)


def _shot(sid: str, steps: tuple, ready: tuple = HERE, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, None, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


# 4.2.0 снимал шлюз и кнопкой карточки устройства («🛑 Не шлюз?», `gwm:`); в 5.0.0 — только из настроек шлюза
REMOVED = {"adm.gw.remove_ask.old", "adm.gw.remove_yes.old", "adm.gw.remove_yes.none",
           # бота шлюза и его токена в 5.0.0 нет
           "adm.gw.remove_yes.token_kept"}
ONE, TWO = gateways(), gateways(2)
CASES: tuple[tuple[Shot, PairWorld, int], ...] = (
    (_shot("adm.gw.edit", (EDIT,), (start(""),)), ONE, 1),
    (_shot("adm.gw.edit.two", (EDIT2,), (start(""),), "настройки второго шлюза — подпись задана"),
     gateways(2, label="дача"), 2),
    (_shot("adm.gw.name", (NAME,)), ONE, 1),
    (_shot("adm.gw.name.done", (text("NAS"),), (*HERE, NAME)), ONE, 1),
    (_shot("adm.gw.label", (LABEL,)), ONE, 1),
    (_shot("adm.gw.label.done", (text("дача"),), (*HERE, LABEL)), ONE, 1),
    (_shot("adm.gw.label.clear", (text("—"),), (*HERE, LABEL)), gateways(label="дача"), 1),
    (_shot("adm.gw.label.gone", (call("шлюз сняли, пока висело приглашение", _gone), text("дача 2")), (*HERE, LABEL)),
     TWO, 2),
    (_shot("adm.gw.lan_nets", (NETS,)), ONE, 1),
    (_shot("adm.gw.lan_nets.done", (text(NET),), (*HERE, NETS)), ONE, 1),
    (_shot("adm.gw.lan_nets.partial", (text(f"{NET} мусор"),), (*HERE, NETS)), ONE, 1),
    (_shot("adm.gw.lan_nets.pairs", (NETS,), title="подсети: приглашение при VPN за шлюзом — «-» не предлагается"),
     gateways(transit=True), 1),
    (_shot("adm.gw.lan_nets.refused", (text("192.168.0.0/22 10.0.2.0/24 10.241.0.0/24 172.16.0.0/15"),), (*HERE, NETS)),
     ONE, 1),
    (_shot("adm.snap.lan.report", SNAP[-1:], SNAP[:-1]), ONE, 1),
    (_shot("adm.snap.lan.open", (start("list-snap-snapkey001"),), SNAP), ONE, 1),
    (_shot("adm.snap.lan.back", (EDIT,), (*SNAP, start("list-snap-snapkey001")), "«⬅️ Назад» снимка — настройки шлюза"),
     ONE, 1),
    (_shot("adm.snap.lan.failed", SNAP[-1:], SNAP[:-1]), ONE, 1),
    (_shot("adm.snap.trace.lan", (start("list-snap-snapkey001-n"),), SNAP), ONE, 1),
    (_shot("adm.gw.remove_ask", (press("gws:remove_ask:1:"),)), ONE, 1),
    (_shot("adm.gw.remove_yes.last", (press("gws:remove_yes:1:"),), (*HERE, press("gws:remove_ask:1:"))), ONE, 1),
    (_shot("adm.gw.remove_ask.active", (press("gws:remove_ask:1:"),)), TWO, 2),
    (_shot("adm.gw.remove_ask.standby", (press("gws:remove_ask:2:"),), (start(""), EDIT2)), TWO, 2),
    (_shot("adm.gw.remove_yes", (press("gws:remove_yes:2:"),), (start(""), EDIT2, press("gws:remove_ask:2:"))), TWO, 2),
)
SHOTS = tuple(c[0] for c in CASES)
NO_SNAP = {"adm.snap.lan.failed"}           # снимок не принятого не записался — хвост счётом


def _keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ключи снимков по порядку, как у эталонов: случайный ключ эталон не зафиксировал бы."""
    n = itertools.count(1)
    monkeypatch.setattr(snaps, "new_key", lambda: f"snapkey{next(n):03d}")


def _no_room(*_: Any) -> str:
    raise sqlite3.OperationalError("database or disk is full")


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_gateway_setup_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, world, count = case
    _keys(monkeypatch)
    if shot.id in NO_SNAP:
        monkeypatch.setattr(snaps, "_keep", _no_room)
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, gateways=count, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
        # шаги снимка — без сессий канала: доставка документа шлюзу и его отклик пришли бы в ленту, когда успеют
        block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
