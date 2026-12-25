"""Главные пользователя и держателя с доступом через шлюзы на стенде двух ролей: доступ «работает» только после
серии удачных тактов живости сервера над подключённым шлюзом — зонды идут по политике, которую агент поставил на
хост, через линк, который рукопожался.

Цена ошибки: пользователь видит «🇷🇺 РФ-доступ 🟢», когда трафик через шлюз не проходит (или наоборот), — и
пишет администратору вместо того, чтобы пользоваться; эталон, собранный записью «работает» мимо такта,
зелёный там, где в работе доступ лежит.
"""
from __future__ import annotations

from typing import Awaitable, Callable

from awgbot.agent.routing.model import UP_STREAK
from awgbot.render.panel import client as client_words
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.kit.shots import Shot, start, take
from tests5.bot.screens.kit.world import PERSON, World

OWNER = 1000                                   # владелец «Вася» у эталона гостя (`CLIENT_TG` 4.2.0)
People = Callable[[World], Awaitable[int]]


async def _vasya(w: World) -> int:
    """«Вася» (чат `PERSON`): два устройства из пяти."""
    cid = await P.owner(w, "Вася", PERSON, limit=5)
    for name in ("Телефон", "Ноутбук"):
        await P.device(w, PERSON, cid, name)
    return cid


async def _lent(w: World) -> int:
    """«Вася» передал «Телефон Артёма» держателю «Артём»."""
    cid = await P.owner(w, "Вася", OWNER)
    await P.lend(w, OWNER, await P.device(w, OWNER, cid, "Телефон Артёма"), P.GUEST, label="Артём")
    return cid


async def _carried(p: Pair, people: People, owner: int, *, ticks: int = UP_STREAK) -> None:
    """Шлюз подключён к серверу с развёрнутым доступом; люди `people`; доступ выдан профилю владельца (включён
    на всех его устройствах, переданных тоже); `ticks` тактов живости; часы на `NOW`, живость AWG замерена.
    Нужно `p.sessions()`."""
    w = p.server.world
    W.at(w, P.NOW - P.LEAD)
    await W.admin(w)
    await WA.routing(w)
    await WP.join(p)
    cid = await people(w)
    await P.rf(w, owner, cid)
    await WP.alive(p, ticks)
    W.at(w, P.NOW)
    await P.alive(w)


CASES: tuple[tuple[Shot, People, int], ...] = (
    (Shot("cl.main.rf", "client", (start(""),), None, catalog.load("client")["cl.main.rf"][0]), _vasya, PERSON),
    (Shot("gst.main.rf", "guest", (start(""),), None, catalog.load("guest")["gst.main.rf"][0], me=P.GUEST),
     _lent, OWNER),
)
SHOTS = tuple(c[0] for c in CASES)             # для потолка «эталон без сценария»


async def _main(tmp_path, monkeypatch, sockdir, case: tuple[Shot, People, int], ticks: int) -> str:
    shot, people, owner = case
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            await _carried(p, people, owner, ticks=ticks)
            return await take(shot, p.server)


async def test_the_user_main_with_access_through_a_live_gateway_is_what_he_saw(tmp_path, monkeypatch, sockdir):
    shot = CASES[0][0]
    catalog.check(shot.role, {shot.id: await _main(tmp_path, monkeypatch, sockdir, CASES[0], UP_STREAK)})


async def test_the_guest_main_with_access_through_a_live_gateway_is_what_he_saw(tmp_path, monkeypatch, sockdir):
    shot = CASES[1][0]
    catalog.check(shot.role, {shot.id: await _main(tmp_path, monkeypatch, sockdir, CASES[1], UP_STREAK)})


async def test_short_of_the_streak_the_access_is_not_yet_working(tmp_path, monkeypatch, sockdir):
    """Тактов меньше серии — доступ ещё «не работает» (до первого замера — тоже): строка главной не зелёная, хотя
    зонды прошли."""
    block = await _main(tmp_path, monkeypatch, sockdir, CASES[0], UP_STREAK - 1)
    seen = catalog.load("client")["cl.main.rf"][1]
    working = client_words.rf_fact("up", "")[1]
    assert block != seen and working in seen and working not in block
