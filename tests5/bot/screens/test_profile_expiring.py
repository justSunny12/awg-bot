"""«🟡 Истекают», продление из него и снятие паузы у администратора — эталоны 4.2.0 на стенде над собранной ролью
сервера: список (один, двое — ближайший сверху, никого), ссылка `/start expiring`, листание (дверь и «продлить»
строки — об одном профиле, последняя страница, ссылка после листания — та же страница),
продление из списка («Отмена» — в список; после продления — список, пока в нём кто-то есть, иначе карточка),
снятие паузы (подтверждение с тумблером; след, карточка, владельцу — уведомление от агента событием).

Цена ошибки: имя и «продлить» одной строки называют разных людей — продлевают не того; после продления
администратор теряет список; пауза снимается не тому или без следа.
"""
from __future__ import annotations

import re
from datetime import timedelta
from typing import Awaitable, Callable

import pytest

from awgbot.bot import paging
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards.profiles.roster import EXPIRING
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases

KS, BR = WP.KS, WP.BR
READY = (start(""),)
LIST = READY + (press("m:expiring"),)


def turn(page: int) -> tuple:
    """Кнопка листания «🟡 Истекают» на страницу `page` (с нуля)."""
    return press(f"pg|expiring|0|{page}|m:expiring")


async def two_expiring(w: World) -> None:
    """Истекают двое (4.2.0: `_two_expiring`): Ксюша — завтра, Боря — через два дня."""
    await WP.people(w)
    await P.dates(w, KS, P.NOW - timedelta(days=29), P.NOW + timedelta(days=1))


def soon(n: int) -> Callable[[World], Awaitable[None]]:
    """`n` месячных подписок, каждая кончается в свой час — ближайшая сверху (4.2.0: `_exp`); профили «Профиль NN»
    — первыми после администратора."""
    async def build(w: World) -> None:
        await A.base(w)
        for i in range(n):
            pid = await P.owner(w, f"Профиль {i:02d}", 3000 + i, limit=1, kind="month")
            assert pid == KS + i
            await P.dates(w, pid, P.NOW - timedelta(days=29), P.NOW + timedelta(hours=2, minutes=30 * i))
        W.at(w, P.NOW)
    return build


TITLES = {"adm.cl.extend_main": "продление с главной — слой над ней", "adm.cl.extend_main.done": "продлено с главной — главная"}
ADDED = set(TITLES)


def _shot(sid: str, steps: tuple, world=WP.people, ready: tuple = READY) -> Shot:
    known = catalog.load("admin").get(sid)
    return Shot(sid, "admin", steps, world, known[0] if known else TITLES[sid], me=ADMIN, ready=ready)


ALONE = (
    _shot("adm.expiring", (press("m:expiring"),)),
    _shot("adm.expiring.empty", (press("m:expiring"),), WP.quiet),
    _shot("adm.expiring.two", (press("m:expiring"),), two_expiring),
    _shot("adm.cl.extend_exp", (press(f"c:extend_exp:{BR}"),)),
    _shot("adm.cl.extend_exp.done", (press(f"p:month:extend:{BR}:1"),), ready=READY + (press(f"c:extend_exp:{BR}"),)),
    _shot("adm.cl.extend_exp.more", (press(f"p:month:extend:{KS}:1"),), two_expiring,
          ready=READY + (press(f"c:extend_exp:{KS}"),)),
    _shot("adm.cl.extend_main", (press(f"c:extend_main:{BR}"),)),
    _shot("adm.cl.extend_main.done", (press(f"p:month:extend:{BR}:1"),), ready=READY + (press(f"c:extend_main:{BR}"),)),
    _shot("adm.paged.expiring.1", (press("m:expiring"),), soon(1)),
    _shot("adm.paged.expiring.25", (press("m:expiring"),), soon(25)),
    _shot("adm.paged.expiring.25.p2", (turn(1),), soon(25), ready=LIST),
    _shot("adm.paged.expiring.61", (press("m:expiring"),), soon(61)),
    _shot("adm.paged.expiring.61.p2", (turn(1),), soon(61), ready=LIST),
    _shot("adm.paged.expiring.61.p4", (turn(3),), soon(61), ready=LIST + (turn(1), turn(2))),
    _shot("adm.paged.expiring.61.again", (start("expiring"),), soon(61), ready=LIST + (turn(1),)),
)
LINK = _shot("adm.link.expiring", (start("expiring"),), None, ready=())

PairWorld = Callable[[Pair], Awaitable[None]]
PAIRED: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.cl.resume", (press(f"c:resume_pause:{KS}"),), None), WP.ks_paused),
    (_shot("adm.cl.resume.yes", (press(f"c:resume_pause_yes:{KS}"),), None,
           ready=READY + (press(f"c:resume_pause:{KS}"),)), WP.ks_paused),
)
SHOTS = ALONE + (LINK,) + tuple(c[0] for c in PAIRED)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_expiring_and_the_extension_from_it_are_what_the_admin_saw_in_the_previous_version(shot, tmp_path,
                                                                                                 monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


async def test_the_expiring_link_is_what_the_admin_saw_in_the_previous_version(tmp_path, monkeypatch, sockdir):
    """Ссылка в чате без живого меню: администратор писал боту, уведомления об активации людей мира доставлены до
    неё, как в 4.2.0."""
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await WP.people(s.world)
        await W.seen(s.world, s.world.admin, "Admin")
        await s.bot.deliver()
        block = await take(LINK, s)
    catalog.check(LINK.role, {LINK.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_lifting_the_pause_is_what_the_admin_saw_in_the_previous_version(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})


def _buttons(block: str) -> list[str]:
    """Данные кнопок в тексте экрана по порядку."""
    return re.findall(r'<tg-button type="callback_data"[^>]* data="([^"]*)"', block)


@pytest.mark.parametrize("page", [0, 1, 3])
async def test_the_buttons_of_a_page_are_the_profiles_of_its_rows(page, tmp_path, monkeypatch, sockdir):
    """Дверь и «продлить» одной строки — об одном профиле."""
    steps = (press("m:expiring"),) + tuple(turn(n) for n in range(1, page + 1))
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(_shot("adm.paged.expiring.61", steps, soon(61)), s)
    last = block.rsplit("= edit #1", 1)[1]
    linked, pressed = (re.findall(rf'data="c:{action}:(\d+)', last) for action in ("open", "extend_exp"))
    assert linked == pressed and len(linked) == paging.ROWS


async def test_after_the_extension_from_expiring_cancel_and_the_toggles_keep_the_way_back(tmp_path, monkeypatch,
                                                                                         sockdir):
    """Тумблеры экрана продления из списка не теряют путь назад: «Отмена» по-прежнему ведёт в список."""
    steps = (press(f"c:extend_exp:{BR}"), press(f"c:ntf_extend:{BR}"), press(f"p:keep_tgl:extend:{BR}:0"))
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(_shot("adm.cl.extend_exp", steps), s)
    last = block.rsplit("= edit #1", 1)[1]
    assert _buttons(last)[-1] == CancelCB(kind=EXPIRING).pack()
