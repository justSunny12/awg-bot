"""Код знакомого человека — эталоны по целевой карте экранов на стенде над собранной ролью сервера: ещё одно
устройство пользователю и гостю, «уже есть доступ», свой код, код от другого владельца, неверный код и `/code` без кода; код друга, которым незнакомец
становится гостем; код профиля, которым гость становится пользователем, — и когда переданного больше, чем мест в его
подписке.

Цена ошибки: человек с доступом отправляет код друга — и остаётся на главной без ответа, а устройство так и не
приходит; гость, ставший пользователем, не знает, что переданное ему теперь в его профиле и не требует настройки.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Awaitable, Callable

import pytest

from awgbot.agent.devices.model import Device
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.shots import Shot, stand, start, take, text
from tests5.bot.screens.kit.world import PERSON, World
from tests5.bot.screens.test_holder_main import GENA, OWNER, artyom

Build = Callable[[World], Awaitable[None]]
KOLYA = 4000                                   # третий владелец: код от второго дарителя у того, кто уже держит


def _person(*, own: bool = False, extra: bool = False, friend: bool = False, held: bool = False) -> Build:
    """Пользователь «Вася» (`PERSON`, код №1) и то, что выпущено после него, — номера кодов сквозные, как в лентах:
    `extra` — профиль «Гена» ждёт кода (№2); `own` — приглашение на своё «Телефон» (№2); `friend` — «Петя» (№2)
    выписал приглашение на «Телефон Пети» (№3); `held` — «Телефон Пети» уже у Васи (№2, №3), «Коля» (№4) выписал
    приглашение (№5)."""
    async def build(w: World) -> None:
        W.at(w, P.NOW - P.LEAD)
        await W.admin(w)
        cid = await P.owner(w, "Вася", PERSON)
        if extra:
            await W.profile(w, "Гена")
        if own:
            await P.invite(w, PERSON, await P.device(w, PERSON, cid, "Телефон"))
        if friend:
            pid = await P.owner(w, "Петя", P.OTHER)
            await P.invite(w, P.OTHER, await P.device(w, P.OTHER, pid, "Телефон Пети"))
        if held:
            await P.hold(w, PERSON)
            kid = await P.owner(w, "Коля", KOLYA)
            await P.invite(w, KOLYA, await P.device(w, KOLYA, kid, "Телефон Коли"))
        W.at(w, P.NOW)
        await P.alive(w)
    return build


def _lent(*names: str, offer: str = "", donor: bool = False) -> Build:
    """Гость «Артём» держит «Телефон Артёма» от «Васи» (коды №1, №2) и ещё `names` от него же; затем `offer` —
    Вася выписал приглашение на это своё устройство, `donor` — «Петя» выписал своё."""
    async def after(w: World, cid: int, dev: Device) -> None:
        for name in names:
            await P.lend(w, OWNER, await P.device(w, OWNER, cid, name), P.GUEST)
        if offer:
            await P.invite(w, OWNER, await P.device(w, OWNER, cid, offer))
        if donor:
            pid = await P.owner(w, "Петя", P.OTHER)
            await P.invite(w, P.OTHER, await P.device(w, P.OTHER, pid, "Телефон Пети"))
    return artyom(after=after)


def _upgrade(sid: str, *names: str, limit: int, title: str) -> Shot:
    """Гость «Артём» держит «Телефон Артёма» и `names` от «Васи»; администратор завёл ему профиль на `limit` устройств и
    писал боту — гость сам предъявляет код приглашения (номер — следующий за кодами передачи, как у эталона)."""
    issued: dict[str, str] = {}

    async def after(w: World, cid: int, dev: Device) -> None:
        for name in names:
            await P.lend(w, OWNER, await P.device(w, OWNER, cid, name), P.GUEST)
        issued["code"] = (await W.profile(w, "Артём", limit)).invite.code
        await W.seen(w, w.admin, "Admin")              # администратору — что гость стал пользователем
    return _gst(sid, (start(lambda: issued["code"]),), artyom(after=after), title)


def _cl(sid: str, said: tuple, world: Build | None, title: str) -> Shot:
    return Shot(sid, "client", said, world, title, signs=((PERSON, "Вася", ""),))


def _gst(sid: str, said: tuple, world: Build, title: str) -> Shot:
    return Shot(sid, "guest", said, world, title, me=P.GUEST, signs=((P.GUEST, "Артём", ""),))


SHOTS = (
    _cl("cl.code.no_arg", (text("/code"),), None, "незнакомец: /code без кода"),
    _cl("cl.code.already", (start("CTEST0000002"),), _person(extra=True),
        "код пользователя у того, у кого уже есть доступ"),
    _cl("cl.code.own_device", (start("FTEST0000002"),), _person(own=True), "код на своё же устройство"),
    _cl("cl.code.friend", (start("FTEST0000003"),), _person(friend=True), "код друга: чужое устройство в держание"),
    _cl("cl.code.other_donor", (start("FTEST0000005"),), _person(held=True), "код от второго дарителя — отказ"),
    _cl("cl.code.invalid", (text("/code FNOSUCHCODE1"),), _person(), "/code с неверным кодом друга"),
    _cl("cl.code.client_no_arg", (text("/code"),), _person(), "/code без кода у пользователя"),
    _cl("cl.link.code_marked", (start("CTEST0000099-n"),), _person(),
        "код, оканчивающийся на «-n», — проверен целиком как код"),
    Shot("gst.start.activate", "guest", (start("FTEST0000002"),), artyom(offered={}), "незнакомец: код друга — гость",
         me=GENA, signs=((GENA, "Гена", ""),)),
    _gst("gst.code.more", (start("FTEST0000003"),), _lent(offer="Приставка"),
         "ещё одно устройство от того же владельца"),
    _gst("gst.code.other_donor", (start("FTEST0000004"),), _lent(donor=True), "код от другого владельца — отказ"),
    _gst("gst.code.other_donor.many", (start("FTEST0000005"),), _lent("Ноутбук Артёма", donor=True),
         "код от другого владельца у гостя с двумя устройствами — отказ"),
    _gst("gst.code.no_arg", (text("/code"),), _lent(), "/code без кода"),
    _gst("gst.code.invalid", (text("/code FNOSUCHCODE1"),), _lent(), "/code с неверным кодом"),
    # после шага чат снимка — пользователя: сторож кнопок судит их по его новой роли (`test_buttons_handled.BECOMES`)
    _upgrade("gst.code.upgrade", limit=3, title="код пользователя — гость становится владельцем"),
    _upgrade("gst.code.upgrade.over", "Ноутбук Артёма", "Планшет Артёма", limit=2,
             title="код пользователя: перенесено больше лимита подписки"),
)
# без агента: нет кода — нечего предъявлять
_SILENT = {"cl.code.no_arg", "cl.code.client_no_arg", "gst.code.no_arg"}


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_a_code_of_a_known_person_answers_as_the_target_map_says(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        built: list[int] = [0]

        async def world(w: World) -> None:
            if shot.world is not None:
                await shot.world(w)
            built[0] = len(s.agent.log.acts)
        block = await take(replace(shot, world=world), s)
        claims = [a for a in s.agent.log.acts[built[0]:] if a[1] == "identity.claim"]
    assert len(claims) == (0 if shot.id in _SILENT else 1), claims
    catalog.check(shot.role, {shot.id: block})
