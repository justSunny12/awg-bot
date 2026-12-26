"""Выбор устройства для шлюза и вопросы перед командой — эталоны на стенде двух ролей (сервер с развёрнутым доступом
и двумя своими устройствами администратора; где нужно — шлюз, подключённый сопряжением): первый шлюз, резервный,
замена устройства шлюза, вопрос «это устройство?» в каждом режиме, новое устройство вместо прежнего, то же заново;
команда сразу и после вопроса — у сообщения подключения (`bot/gateways/joining.py`). Отказы входа, перенос настроек SSH-доступа, устаревшие кнопки и
двойное «да» — поведением (`tests5/bot/gateways/test_join.py`).

Цена ошибки: администратор видит не тот режим (первый шлюз там, где он станет резервным), вопрос о замене не говорит,
что трафик уйдёт на резерв, кнопка «да» выпускает команду не для выбранного устройства.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.updates import api as updates_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Step, press, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

PairWorld = Callable[[Pair], Awaitable[None]]
OPEN_NEW = press("gws:join:0:")
OPEN_1 = press("gws:join:1:")
MACBOOK = 2                                  # второе своё устройство администратора по порядку заведения


def world(*, joined: bool = False, alive: bool = False) -> PairWorld:
    """Администратор с двумя своими устройствами, доступ развёрнут, выпуски прочитаны; `joined` — шлюз уже подключён,
    `alive` — и несёт трафик: выбор маршрутизации сделан тактами живости."""
    async def build(p: Pair) -> None:
        w = p.server.world
        await A.base(w)
        await A.routing(w)
        for name in ("iPhone", "MacBook"):
            await P.device(w, w.admin, A.ADM, name)
        if joined:
            await WP.join(p, 0)
        if alive:
            await WP.alive(p)
        await w.wire(w.admin, updates_api.Api, "updates", "check")
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, steps: tuple[Step, ...], ready: tuple[Step, ...] = (), title: str = "") -> Shot:
    return Shot(sid, "admin", steps, None, title or catalog.load("admin")[sid][0], me=ADMIN, ready=(start(""), *ready))


ADDED: set[str] = set()
REMOVED = {
    # «шлюзов столько, сколько можно» и «свободных слотов нет» — окно на экране, откуда пришли, а не экран; слова —
    # tests5/bot/gateways/test_join.py
    "adm.rt.gw.full", "adm.rt.new_ask.full",
    # «из моих устройств» — не отдельный экран: список своих устройств стоит на самом выборе (`adm.rt.gw`,
    # `adm.rt.gw.standby`); пустой список — строка выбора, поведением
    "adm.rt.pick_list", "adm.rt.pick_list.empty", "adm.rt.pick_list.standby",
    # токена бота шлюза нет: новое устройство нового шлюза выпускает команду сразу (`adm.rt.new_ask`), номер и имя
    # слота называет агент
    "adm.rt.new_ask.standby", "adm.rt.new_yes.slot7", "adm.rt.new_yes.known",
}
CASES: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.rt.gw", (OPEN_NEW,), title="первый шлюз: свои устройства списком"), world()),
    (_shot("adm.rt.gw.standby", (OPEN_NEW,), title="резервный шлюз: свои устройства списком"), world(joined=True)),
    (_shot("adm.rt.gw.replace", (OPEN_1,), title="замена устройства шлюза: активный, это же заново"),
     world(joined=True, alive=True)),
    (_shot("adm.rt.pick", (press(f"gws:join_dev:0:{MACBOOK}"),), (OPEN_NEW,)), world()),
    (_shot("adm.rt.pick.standby", (press(f"gws:join_dev:0:{MACBOOK}"),), (OPEN_NEW,)), world(joined=True)),
    (_shot("adm.rt.pick.replace", (press(f"gws:join_dev:1:{MACBOOK}"),), (OPEN_1,)), world(joined=True, alive=True)),
    (_shot("adm.rt.new_ask.replace", (press("gws:join_new:1:"),), (OPEN_1,)), world(joined=True, alive=True)),
    (_shot("adm.rt.same_ask", (press("gws:join_same:1:"),), (OPEN_1,)), world(joined=True, alive=True)),
)
SHOTS = tuple(c[0] for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_the_device_choice_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, chosen = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await chosen(p)
        block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
