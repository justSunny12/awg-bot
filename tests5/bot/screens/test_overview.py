"""Обзоры администратора — эталоны 4.2.0 на стенде над собранной ролью сервера: «📶 Онлайн», «📊 Трафик» и трафик
профиля, «🚚 Переезд» и переезд профиля — кнопкой главной, ссылкой без живого меню и при живой главной, ссылкой на
профиль, которого нет; счёт обзора переезда против строки переезда главной.

Цена ошибки: администратор видит на связи не тех, трафик месяца без РФ-строки или с чужими профилями, обзор
переезда «все переехали», когда ждут его собственные устройства, а главная говорит обратное; ссылка на пропавший
профиль роняет экран вместо главной.
"""
from __future__ import annotations

import re

import pytest

from awgbot.bot import paging
from awgbot.render.overview import progress
from awgbot.render.panel import admin as panel_admin
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, run, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_pair_admin import Main, _world

MAIN = (start(""),)


def _shot(sid: str, steps: tuple, world: WorldFn | None = None, ready: tuple = MAIN) -> Shot:
    return Shot(sid, "admin", steps, world, catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


def people(*, online: bool = True) -> WorldFn:
    """Типичная установка без шлюзов (4.2.0: `_people`); администратор писал боту — ссылка приходит без меню."""
    async def build(w: World) -> None:
        await A.people(w, online=online)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


async def quiet(w: World) -> None:
    """Только администратор: трафика нет, переезда нет."""
    await A.base(w)
    await A.finish(w)


def many(n: int, *, one: bool = False, traffic: bool = True) -> WorldFn:
    """Длинный список (4.2.0: `_paged`): `n` владельцев «Профиль NN» по телефону «Тел NN» — или, с `one`, у Ксюши
    `n` телефонов (не на связи); владельцы — на связи; `traffic` — у `i`-го за месяц ↑(i+1)·0,1 ГБ ↓0,01 ГБ (трафик
    растёт к концу списка), без него трафика за месяц нет, как в мире «Онлайн» 4.2.0."""
    async def build(w: World) -> None:
        await A.base(w)
        devs = []
        if one:
            ks = await P.owner(w, "Ксюша", 2001, limit=n)
            devs = [await P.device(w, 2001, ks, f"Тел {i:02}") for i in range(n)]
        else:
            for i in range(n):
                prof = await P.owner(w, f"Профиль {i:02}", 3000 + i)
                devs.append(await P.device(w, 3000 + i, prof, f"Тел {i:02}"))
        P.poll(w)
        model = w.agent.model
        for i, dev in enumerate(devs):
            peer = model.peer_of(dev.address)
            if traffic:
                peer.rx, peer.tx = peer.rx + (i + 1) * P.G // 10, peer.tx + P.G // 100
            if not one:
                peer.handshake = int(P.NOW.timestamp())
        W.at(w, P.NOW)
        P.poll(w)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


ONLINE, TRAFFIC = press("m:online"), press("m:traffic")
KS_TRAFFIC = start(f"traffic-{A.KS}")
PAGED = (
    _shot("adm.paged.online.1", (ONLINE,), many(1, traffic=False)),
    _shot("adm.paged.online.25", (ONLINE,), many(25, traffic=False)),
    _shot("adm.paged.online.61", (ONLINE,), many(61, traffic=False)),
    _shot("adm.paged.online.61.p2", (ONLINE, press("pg|online|0|1|m:online")), many(61, traffic=False)),
    _shot("adm.paged.online.61.p3", (press("pg|online|0|2|m:online"),), many(61, traffic=False), ready=MAIN + (ONLINE,)),
    _shot("adm.paged.online.61.again", (start("online"),), many(61, traffic=False),
          ready=MAIN + (ONLINE, press("pg|online|0|1|m:online"))),
    _shot("adm.paged.online.61.menu", (press("m:main"),), many(61, traffic=False),
          ready=MAIN + (ONLINE, press("pg|online|0|1|m:online"))),
    _shot("adm.paged.traffic.1", (TRAFFIC,), many(1)),
    _shot("adm.paged.traffic.25", (TRAFFIC,), many(25)),
    _shot("adm.paged.traffic.61", (TRAFFIC,), many(61)),
    _shot("adm.paged.traffic.61.p3", (press("pg|traffic|0|2|m:traffic"),), many(61), ready=MAIN + (TRAFFIC,)),
    _shot("adm.paged.traffic.61.again", (start("traffic"),), many(61),
          ready=MAIN + (TRAFFIC, press("pg|traffic|0|1|m:traffic"))),
    _shot("adm.paged.trdev.1", (KS_TRAFFIC,), many(1, one=True), ready=()),
    _shot("adm.paged.trdev.25", (KS_TRAFFIC,), many(25, one=True), ready=()),
    _shot("adm.paged.trdev.61", (start(""), KS_TRAFFIC), many(61, one=True), ready=()),
    _shot("adm.paged.trdev.61.p2", (KS_TRAFFIC, press(f"pg|traffic_dev|{A.KS}|1|c:traffic:{A.KS}")),
          many(61, one=True), ready=()),
    _shot("adm.paged.trdev.61.back", (KS_TRAFFIC, TRAFFIC), many(61, one=True), ready=()),
)
ALONE = PAGED + (
    _shot("adm.online", (press("m:online"),), people()),
    _shot("adm.online.empty", (press("m:online"),), people(online=False)),
    _shot("adm.link.online", (start("online"),), people(), ready=()),
    _shot("adm.traffic.empty", (press("m:traffic"),), quiet),
    _shot("adm.migration.empty", (press("m:migration"),), quiet),
)
# мир со шлюзом, несущим трафик (`world_admin.carried`): РФ-строки трафика и переезд профилей — как на главной 4.2.0
CARRIED, MOVING = Main(), Main(moving=True)
PAIRED: tuple[tuple[Shot, Main], ...] = (
    (_shot("adm.traffic", (press("m:traffic"),)), CARRIED),
    (_shot("adm.traffic.old_back", (press("m:traffic_local"),)), CARRIED),
    (_shot("adm.link.traffic", (start("traffic"),), ready=()), CARRIED),
    (_shot("adm.link.traffic_local", (start("traffic_local"),), ready=()), CARRIED),
    (_shot("adm.link.traffic.live", (start(""), start("traffic")), ready=()), CARRIED),
    (_shot("adm.link.traffic_local.live", (start(""), start("traffic_local")), ready=()), CARRIED),
    (_shot("adm.link.traffic_dev", (start(f"traffic-{A.KS}"),), ready=()), CARRIED),
    (_shot("adm.link.traffic_dev.idle", (start(f"traffic-{A.KS}"),), ready=()), CARRIED),
    (_shot("adm.link.traffic.new", (start(""), start(f"traffic-{A.KS}-t-n")), ready=()), CARRIED),
    (_shot("adm.link.traffic_dev.missing", (start("traffic-99"),), ready=()), CARRIED),
    (_shot("adm.migration", (press("m:migration"),)), MOVING),
    (_shot("adm.link.migration", (start("migration"),), ready=()), MOVING),
    (_shot("adm.link.migration_cl", (start(f"migration-{A.KS}"),), ready=()), MOVING),
    (_shot("adm.link.migration_cl.missing", (start("migration-99"),), ready=()), MOVING),
)
SHOTS = ALONE + tuple(c[0] for c in PAIRED)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_the_overviews_are_what_the_admin_saw_in_the_previous_version(shot, named_host, tmp_path, monkeypatch,
                                                                            sockdir):
    monkeypatch.setattr(paging, "_pages", {})
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_overviews_with_a_gateway_are_what_the_admin_saw(case, named_host, tmp_path, monkeypatch, sockdir):
    monkeypatch.setattr(paging, "_pages", {})
    shot, m = case
    releases = Releases()
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": releases}) as p:
        with p.sessions():
            await _world(p, m, releases)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})


def _numbers(found: list[tuple[str, ...]]) -> list[tuple[int, ...]]:
    return [tuple(int(x) for x in row) for row in found]


async def _moving_late(p: Pair) -> None:
    """Переезд, где ждут и устройства администратора, и ноутбук Ксюши (рукопожался сутки назад — в составе, но не
    переехал): в обзоре два профиля «⏳», ни одного «🟢»."""
    w = p.server.world
    await A.carried(p)
    await A.migration(w, live=("Ноутбук",))
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


@pytest.mark.parametrize("world", [None, _moving_late], ids=["moving", "moving_late"])
async def test_the_move_overview_adds_up_to_the_move_line_of_the_main(world, named_host, tmp_path, monkeypatch,
                                                                      sockdir):
    """Сколько профилей переехало целиком и из скольких — одно и то же на главной и по записям обзора: профиль
    администратора в обзоре есть, шлюзы — ни там, ни там."""
    monkeypatch.setattr(paging, "_pages", {})
    releases = Releases()
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": releases}) as p:
        with p.sessions():
            if world is None:
                await _world(p, MOVING, releases)
            else:
                await world(p)
            main = await run(Shot("main", "admin", MAIN, me=ADMIN), p.server)
            over = await run(Shot("overview", "admin", (press("m:migration"),), me=ADMIN), p.server)
    shown = [[c.body for c in rec.calls if c.body][-1] for rec in (main, over)]
    rows = []
    for sign, tail in re.findall(r"^(🟢|⏳) .+?: (\d+[^\d\n]+\d+[^\d\n]*)$", shown[1], re.M):
        d, t = _numbers(re.findall(r"(\d+)\D+(\d+)", tail))[0]
        assert tail == progress.of(d, t), tail
        rows.append((sign, d, t))
    assert rows, shown
    done = sum(1 for _, d, t in rows if d == t)
    assert done == sum(1 for sign, _, _ in rows if sign == "🟢")
    # строка главной — словами главной с теми же числами: обзор и главная считают одно и то же
    full = panel_admin.migration_line((done, len(rows), 0, 0, 0, 0), "x")
    said = full[full.rindex(">", 0, full.index("</a>")) + 1:]
    assert shown[0].count(said) == 1, (said, shown[0])
