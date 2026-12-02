"""Период и продление профиля у администратора — эталоны 4.2.0 на стенде над собранной ролью сервера: период
(приглашение начала, «-» и «➡️ Не менять», тумблер, не дата, итог датой и «0» — бессрочно), продление (с остатком,
тумблеры остатка и «уведомить», истёкшая, долг отсрочки в три дня и в неделю, бессрочная, «∞» из прежнего
сообщения), ссылка `/start extend-<n>` из «Истекают»; продление с картой и уведомлением владельцу — на стенде двух
ролей. Уведомление владельцу о правке приходит от агента событием, его доставляет цикл событий стенда.

Цена ошибки: администратор продлевает не тем сроком или с потерей остатка, видит сроки короче долга отсрочки,
продлевает бессрочную, «не менять» делает подписку бессрочной, а кнопка из старого сообщения меняет подписку.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Awaitable, Callable

import pytest

from awgbot.agent.settings import api as settings_api
from awgbot.agent.subscription import api as subscription_api

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_profile_edit import forever

KS, BR = WP.KS, WP.BR
READY = (start(""),)
PERIOD = READY + (press(f"c:edit_period:{KS}"),)
PERIOD_END = PERIOD + (text("-"),)
EXTEND = READY + (press(f"c:extend:{KS}"),)


def grace(days: int) -> Callable[[World], Awaitable[None]]:
    """Боря брал отсрочку на `days` дней (4.2.0: `_br_grace`, `_br_grace_week` — долг полем): отсрочка положена
    только годовой — продление годом, отсрочка владельцем, затем прежний конец через два дня."""
    async def build(w: World) -> None:
        await WP.people(w)
        await w.wire(w.admin, settings_api.Api, "settings", "set", "grace.grace_days", str(days))
        await w.wire(w.admin, subscription_api.Api, "subscription", "extend", BR, "year", False, False)
        end = P.NOW + timedelta(days=2)
        await P.dates(w, BR, P.NOW, end)
        await w.wire(WP.BR_TG, subscription_api.Api, "subscription", "grace_take", BR)
        await P.dates(w, BR, P.NOW, end)
    return build


async def ks_dated(w: World) -> None:
    """Период Ксюши — ровно год от `NOW` (4.2.0: `_people` заводил её в `NOW`, мир 5.0 — за `LEAD` до него)."""
    await WP.people(w)
    await P.dates(w, KS, P.NOW, P.NOW + timedelta(days=365))


def _shot(sid: str, steps: tuple, world=WP.people, ready: tuple = READY) -> Shot:
    known = catalog.load("admin").get(sid)
    return Shot(sid, "admin", steps, world, known[0] if known else "", me=ADMIN, ready=ready)


ALONE = (
    _shot("adm.cl.period", (press(f"c:edit_period:{KS}"),), ks_dated),
    _shot("adm.cl.period.start", (text("-"),), ks_dated, ready=PERIOD),
    _shot("adm.cl.period.keep", (press(f"c:period_keep:{KS}"),), ks_dated, ready=PERIOD),
    _shot("adm.cl.period.notify_off", (press(f"c:ntf_period:{KS}"),), ks_dated, ready=PERIOD),
    _shot("adm.cl.period.bad", (text("вчера"),), ks_dated, ready=PERIOD),
    _shot("adm.cl.period.done", (text("15.10.2027"),), ks_dated, ready=PERIOD_END),
    _shot("adm.cl.period.forever", (text("0"),), ks_dated, ready=PERIOD_END),
    _shot("adm.cl.extend", (press(f"c:extend:{KS}"),)),
    _shot("adm.cl.extend.keep_off", (press(f"p:keep_tgl:extend:{KS}:0"),), ready=EXTEND),
    _shot("adm.cl.extend.keep_on", (press(f"p:keep_tgl:extend:{KS}:1"),),
          ready=EXTEND + (press(f"p:keep_tgl:extend:{KS}:0"),)),
    _shot("adm.cl.extend.notify_off", (press(f"c:ntf_extend:{KS}"),), ready=EXTEND),
    _shot("adm.cl.extend.expired", (press(f"c:extend:{BR}"),), WP.br_expired),
    _shot("adm.cl.extend.grace", (press(f"c:extend:{BR}"),), grace(3)),
    _shot("adm.cl.extend.grace_week", (press(f"c:extend:{BR}"),), grace(7)),
    _shot("adm.cl.extend.forever", (press(f"c:extend:{WP.FOREVER}"),), forever),
    _shot("adm.cl.extend.never", (press(f"p:never:extend:{KS}:1"),)),
)
LINK = _shot("adm.link.extend", (start(f"extend-{BR}"),), None, ready=())
# итог периода: экран и уведомление владельцу — как в 4.2.0, порядок удаления служебных сообщений — нет (живое меню
# под приглашением уходит последним); до решения о порядке эталоны ждут без сценария
UNORDERED = tuple(s for s in ALONE if s.id in ("adm.cl.period.done", "adm.cl.period.forever"))
ALONE = tuple(s for s in ALONE if s not in UNORDERED)

PairWorld = Callable[[Pair], Awaitable[None]]
PAIRED: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.cl.extend.done", (press(f"p:month:extend:{KS}:1"),), None), WP.carried_late),
)
SHOTS = ALONE + (LINK,) + tuple(c[0] for c in PAIRED)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_period_and_extension_are_what_the_admin_saw_in_the_previous_version(shot, tmp_path, monkeypatch,
                                                                                    sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_extension_with_the_card_is_what_the_admin_saw_in_the_previous_version(case, tmp_path, monkeypatch,
                                                                                         sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})


async def _sub(w: World, profile: int):
    return await w.wire(w.admin, subscription_api.Api, "subscription", "get", profile)


async def test_an_infinite_term_from_an_old_message_leaves_the_subscription_as_it_was(tmp_path, monkeypatch,
                                                                                      sockdir):
    """«∞» продления агент отвергает (`forever`): всплывашка «кнопка устарела», подписка та же."""
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await WP.people(s.world)
        before = await _sub(s.world, KS)
        await take(_shot("adm.cl.extend.never", (press(f"p:never:extend:{KS}:1"),), None), s)
        assert await _sub(s.world, KS) == before


async def test_the_extension_link_from_expiring_is_what_the_admin_saw_in_the_previous_version(tmp_path, monkeypatch,
                                                                                            sockdir):
    """Ссылка в чате без живого меню: администратор писал боту, уведомления об активации людей мира доставлены до
    неё, как в 4.2.0."""
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await WP.people(s.world)
        await W.seen(s.world, s.world.admin, "Admin")
        await s.bot.deliver()
        block = await take(LINK, s)
    catalog.check(LINK.role, {LINK.id: block})


@pytest.mark.parametrize("shot", UNORDERED, ids=[s.id for s in UNORDERED])
async def test_the_period_result_is_the_edit_screen_with_the_note_and_the_owner_is_told(shot, tmp_path, monkeypatch,
                                                                                       sockdir):
    """Итог периода: служебное убрано, экран правки с итогом первой строкой, владельцу — уведомление; каждый чат —
    те же вызовы, что у 4.2.0, кроме порядка удалений в чате администратора."""
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    want = catalog.streams(catalog.load("admin")[shot.id][1])
    got = catalog.streams(block)
    assert got[0] == want[0] and {k: v for k, v in got[1].items() if k} == {k: v for k, v in want[1].items() if k}
    mine, theirs = got[1][""], want[1][""]
    assert sorted(mine[:-1]) == sorted(theirs[:-1]) and mine[-1] == theirs[-1]
