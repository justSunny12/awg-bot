"""«👥 Кому доступен РФ-доступ» администратора — эталоны на стенде двух ролей (сервер и подключённый шлюз, доступ через
шлюзы развёрнут и включён операциями администратора; люди типичной установки): список, касание «разрешить», «всем» в обе
стороны, кнопка прежнего выпуска, список без профилей и выключенный доступ. Пропавший профиль, пачки «всем», отказы и
листание — поведением (`tests5/bot/gateways/test_users.py`).

Цена ошибки: администратор видит профиль разрешённым, когда запись не прошла, или администратора среди тех, кому
разрешают; «✅ Применить» прежнего сообщения меняет разрешения.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Step, press, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

PairWorld = Callable[[Pair], Awaitable[None]]
OPEN = press("set:rt_users:open::")
EVERY = press("set:rt_users:do:all:on")
DENY = press("set:rt_users:do:all:off")
BORYA = A.KS + 1                                 # профиль Бори у типичной установки: заведён следом за Ксюшей


def gateway(*, enabled: bool = True, people: bool = True) -> PairWorld:
    """Администратор, развёрнутый доступ и шлюз, подключённый сопряжением; `people` — люди типичной установки."""
    async def build(p: Pair) -> None:
        w = p.server.world
        await A.base(w)
        await A.routing(w, enabled=enabled)
        await WP.join(p, 0)
        if people:
            await A.crowd(w)
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, steps: tuple[Step, ...], ready: tuple[Step, ...] = (), title: str = "") -> Shot:
    return Shot(sid, "admin", steps, None, title or catalog.load("admin")[sid][0], me=ADMIN, ready=(start(""), *ready))


# у 4.2.0 экрана без профилей и при выключенном доступе не было
ADDED = {"adm.rt.users.none", "adm.rt.users.off", "adm.rt.users.all.ask"}
REMOVED = {
    # «✅ Применить» больше нет: касание пишет сразу (`adm.rt.users.allow`, `adm.rt.users.all`, `adm.rt.users.all.off`), а
    # слово человеку агент шлёт итогом через минуту после последнего касания — его проверяет
    # tests5/net/routing/test_routing_grants_told.py
    "adm.rt.users.allow.apply", "adm.rt.users.all.apply", "adm.rt.users.all.off.apply",
}
CASES: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.rt.users", (OPEN,), title="кому доступен: никому не разрешён — у каждого «разрешить»"), gateway()),
    (_shot("adm.rt.users.allow", (press(f"set:rt_users:do:{BORYA}:on"),), (OPEN,),
           title="разрешить профилю — одно касание, строка меняется на месте"), gateway()),
    (_shot("adm.rt.users.apply.stale", (press("set:rt:do:allow_apply:"),), (OPEN,),
           title="«✅ Применить» сообщения прежнего выпуска — кнопка устарела"), gateway()),
    (_shot("adm.rt.users.all", (EVERY,), (OPEN,), title="«✅ Разрешить всем» — одной записью, остаётся «☑️ Запретить всем»"),
     gateway()),
    (_shot("adm.rt.users.all.ask", (DENY,), (OPEN, EVERY), title="«☑️ Запретить всем» — вопрос: у скольких доступ пропадёт"),
     gateway()),
    (_shot("adm.rt.users.all.off", (press("set:rt_users:do:all!:off"),), (OPEN, EVERY, DENY),
           title="«Запретить» вопроса — доступ запрещён всем"), gateway()),
    (_shot("adm.rt.users.none", (OPEN,), title="кому доступен: профилей, кроме администратора, нет — «➕ Профиль»"),
     gateway(people=False)),
    (_shot("adm.rt.users.off", (OPEN,), title="кому доступен при выключенном РФ-доступе — одна строка"),
     gateway(enabled=False)),
)
SHOTS = tuple(c[0] for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_who_has_the_access_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
        block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
