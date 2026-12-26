"""Начать, завершить и отменить переезд под «🔧 Сервис» — эталоны на стенде над собранной ролью сервера: вопросы слоем,
итоги сообщением под меню, длинный перечень тех, кто потеряет связь, — хвостом на список и на снимок, снимок по ссылке
итога.

Цена ошибки: завершение предложено без имён тех, кто потеряет связь; шлюз теряет связь без предупреждения; итог не
говорит, что сделано; хвост «и ещё N» никуда не ведёт.
"""
from __future__ import annotations

import itertools
from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.migration import api as migration_api
from awgbot.agent.settings import api as settings_api
from awgbot.bot.store import snaps
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_settings import held, host, opened

PairWorld = Callable[[Pair], Awaitable[None]]
HOST = {"app.timezone": ""}                                # ключа нет — пояс сервера
START, FINISH, CANCEL = "set:mig:do:start:", "set:mig:do:finish:", "set:mig:do:cancel:"
SVC = opened("svc")
# у шлюза в 5.0.0 нет своего бота: ссылки на чат его бота нет ни у кого, вид один — adm.set.mig.finish.old_uplink
REMOVED = {"adm.set.mig.finish.old_uplink.nobot"}


async def _moving(w: World) -> None:
    await w.wire(w.admin, migration_api.Api, "migration", "prepare", None, None)
    await w.wire(w.admin, migration_api.Api, "migration", "start")


def prepared() -> WorldFn:
    """Установка с людьми; второй интерфейс поднят, переезд не включён."""
    base = held(HOST)

    async def build(w: World) -> None:
        await base(w)
        await w.wire(w.admin, migration_api.Api, "migration", "prepare", None, None)
    return build


def crowded(owners: int, devices: int, name: str) -> WorldFn:
    """Переезд идёт, а никто не переехал: `owners` профилей по `devices` недавно активных устройств, имена — по
    образцу `name` (номер профиля и устройства)."""
    async def build(w: World) -> None:
        host(w)
        await A.base(w)
        for key, value in HOST.items():
            await w.wire(w.admin, settings_api.Api, "settings", "set", key, value)
        now = int(w.clock.now().timestamp())
        for o in range(owners):
            pid = await P.owner(w, f"Профиль {o:02}" if owners > 1 else "Ксюша", 3000 + o, limit=max(devices, 3))
            for d in range(devices):
                dev = await P.device(w, 3000 + o, pid, name.format(o=o, d=d))
                w.agent.model.peer_of(dev.address).handshake = now - 86400
        P.poll(w)
        await _moving(w)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, steps: tuple, world: WorldFn | None, *, ready: tuple = SVC, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


ODD = crowded(1, 25, "iPhone {d} <дача> & «гараж» ёёёёёёёёёёёёёёё")
FIFTY = crowded(50, 1, "Тел {o:02}")
SHOTS_ALONE = (
    _shot("adm.set.mig.start", (press(START),), prepared()),
    _shot("adm.set.mig.start.yes", (press("set:mig:do:start!:"),), prepared(), ready=(*SVC, press(START))),
    _shot("adm.set.mig.finish", (press(FINISH),), held(HOST, moving=True)),
    _shot("adm.set.mig.finish.yes", (press("set:mig:do:finish!:"),), held(HOST, moving=True), ready=(*SVC, press(FINISH))),
    _shot("adm.set.mig.cancel", (press(CANCEL),), held(HOST, moving=True)),
    _shot("adm.set.mig.cancel.yes", (press("set:mig:do:cancel!:"),), held(HOST, moving=True), ready=(*SVC, press(CANCEL))),
    _shot("adm.list.migdrop.confirm", (press(FINISH),), ODD,
          title="«🚚 Завершить переезд?» — длинные имена: сколько влезает и «и ещё N» ссылкой на список"),
    _shot("adm.snap.mig.finish", (press("set:mig:do:finish!:"),), FIFTY, ready=(*SVC, press(FINISH))),
    _shot("adm.snap.mig.open", (start("list-snap-snapkey001-n"),), FIFTY,
          ready=(*SVC, press(FINISH), press("set:mig:do:finish!:"))),
)


def carried(*, moving: bool) -> PairWorld:
    """Сервер со шлюзом, который несёт трафик; `moving` — переезд идёт, а шлюз ещё на прежнем аплинке."""
    async def build(p: Pair) -> None:
        w = p.server.world
        await A.carried(p)
        for key, value in HOST.items():
            await w.wire(w.admin, settings_api.Api, "settings", "set", key, value)
        if moving:
            await A.migration(w)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


PAIRED: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.set.mig.finish.old_uplink", (press(FINISH),), None, title="завершить переезд? шлюз на прежнем аплинке"),
     carried(moving=True)),
    (_shot("adm.set.svc.keys", (press("set:svc:open::"),), None, ready=opened("svc")[:2]), carried(moving=False)),
)
SHOTS = SHOTS_ALONE + tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("shot", SHOTS_ALONE, ids=[s.id for s in SHOTS_ALONE])
async def test_the_move_acts_are_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    n = itertools.count(1)                                 # ключи снимков по счёту: случайный ключ эталон не сверит
    monkeypatch.setattr(snaps, "new_key", lambda: f"snapkey{next(n):03d}")
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_service_of_a_server_with_a_gateway(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
        block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
