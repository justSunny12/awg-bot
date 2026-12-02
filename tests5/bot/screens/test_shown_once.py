"""Коды на один показ по проводу: повтор доставки нажатия тем же ключом действия.

Действие, которое заводит ресурс (профиль, устройство с пределом, приостановку), секрета не отдаёт: его повтор
тем же ключом получает прежний ответ целиком — номер заведённого человек видит всегда, второго ресурса нет.
Выпуск кода (приглашение, передача устройства, её перевыпуск, выход из приостановки письмом) повтором тем же
ключом получает `failed{shown_once}` и второй раз не исполняется; новый код — новым нажатием, прежний после этого
не принимается. Код не лежит ни в таблице исходов, ни в журнале действий.

Цена ошибки: повтор доставки заводит второй профиль или устройство либо не может назвать номер заведённого;
код, показанный однажды, повтор отдаёт снова (он хранится сутки в таблице исходов) или молча гасит выпуском
нового; предъявленный код остаётся в базе в отпечатке или журнале.
"""
from __future__ import annotations

import sqlite3
from contextlib import AbstractContextManager
from typing import Any

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.users import api as users_api
from awgbot.bot.agent import acting, written
from awgbot.proto.errors import RemoteError
from tests5.bot._chat import BOT_ID
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.shots import Stand, stand

OWNER = 2002
FRIEND = 3003


def _turn(uid: int, n: int) -> AbstractContextManager[None]:
    """Одно обновление человека: действия внутри — под ключами этого обновления по порядку; тот же `n` ещё раз —
    повтор доставки того же обновления. Номера — выше тех, что берёт мир."""
    return acting(f"telegram:{uid}", written(BOT_ID, 0, 10_000 + n))


def _of(s: Stand, api: type, module: str) -> Any:
    return s.world.link.of(api, module)


def _shown(e: pytest.ExceptionInfo[RemoteError]) -> bool:
    return (e.value.name, e.value.data.get("why")) == ("failed", "shown_once")


def _kept(s: Stand) -> str:
    """Всё, что агент хранит о действиях под ключом: исходы, отпечатки, журнал действий."""
    con = sqlite3.connect(s.agent.rig.kernel.path)
    try:
        rows = [*con.execute("SELECT key, print, outcome FROM kernel_idem").fetchall(),
                *con.execute("SELECT actor, op, target, outcome FROM action_log").fetchall()]
    finally:
        con.close()
    return repr(rows)


async def test_a_repeated_new_profile_gives_the_same_profile_and_its_invite_is_not_shown_again(tmp_path, monkeypatch,
                                                                                                 sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        w = s.world
        await W.admin(w)
        before = len(w.inner("users").list().items)
        people, users = _of(s, people_api.Api, "people"), _of(s, users_api.Api, "users")
        with _turn(w.admin, 1):
            made = await people.create("Ann", 3, None)
            code = (await users.invite(made.id)).code
        with _turn(w.admin, 1):
            again = await people.create("Ann", 3, None)
            with pytest.raises(RemoteError) as e:
                await users.invite(again.id)
        assert again == made, "повтор заведения не назвал заведённый профиль"
        assert _shown(e), e.value
        assert len(w.inner("users").list().items) == before + 1, "повтор доставки завёл второй профиль"
        with _turn(w.admin, 2):
            fresh = (await users.invite(made.id)).code
        assert fresh != code
        kept = _kept(s)
        with pytest.raises(RemoteError) as old:
            await W.claim(w, W.PERSON, code)
        assert old.value.data.get("why") == "code_unknown", "прежний код после нового выпуска принят"
        assert (await W.claim(w, W.PERSON, fresh)).target == made.id
        claimed = _kept(s)
    assert code not in kept and fresh not in kept, "код приглашения лежит в таблице исходов или журнале"
    assert fresh not in claimed, "предъявленный код лежит в таблице исходов или журнале"


async def test_a_repeated_limited_device_gives_the_same_device_and_its_handover_code_is_not_shown_again(
        tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        w = s.world
        await W.admin(w)
        owner = await P.owner(w, "Ann", OWNER)
        people, devices = _of(s, people_api.Api, "people"), _of(s, devices_api.Api, "devices")
        with _turn(OWNER, 1):
            dev = await people.device_limited(owner, "Phone", 0)
            first = (await devices.handover(dev.id)).code
        with _turn(OWNER, 1):
            again = await people.device_limited(owner, "Phone", 0)
            with pytest.raises(RemoteError) as e:
                await devices.handover(again.id)
        assert again == dev, "повтор заведения не назвал заведённое устройство"
        assert _shown(e), e.value
        assert [d.id for d in w.inner("devices").of_profile(owner)] == [dev.id], "повтор завёл второе устройство"
        with _turn(OWNER, 2):
            second = (await devices.handover(dev.id)).code
        with _turn(OWNER, 3):
            third = (await devices.handover_regenerate(dev.id)).code
        with _turn(OWNER, 3), pytest.raises(RemoteError) as e:
            await devices.handover_regenerate(dev.id)
        assert _shown(e), e.value
        assert len({first, second, third}) == 3
        kept = _kept(s)
        for gone in (first, second):
            with pytest.raises(RemoteError) as old:
                await W.claim(w, FRIEND, gone)
            assert old.value.data.get("why") == "code_unknown", "прежний код передачи после нового выпуска принят"
        assert (await W.claim(w, FRIEND, third)).target == dev.id
    assert not [c for c in (first, second, third) if c in kept], "код передачи лежит в таблице исходов или журнале"


async def test_a_repeated_pause_gives_the_same_pause_and_its_resume_code_is_not_shown_again(tmp_path, monkeypatch,
                                                                                             sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        w = s.world
        await W.admin(w)
        owner = await P.owner(w, "Ann", OWNER, kind="year")
        sub = _of(s, subscription_api.Api, "subscription")
        with _turn(OWNER, 1):
            paused = await sub.pause(owner, 5)
            first = await sub.resume_code(owner)
        with _turn(OWNER, 1):
            again = await sub.pause(owner, 5)
            with pytest.raises(RemoteError) as e:
                await sub.resume_code(owner)
        assert again == paused, "повтор приостановки не назвал её срок"
        assert _shown(e), e.value
        inner = w.inner("subscription")
        assert inner.get(owner).pause.reserved_days == 5, "повтор доставки приостановил второй раз"
        with _turn(OWNER, 2):
            second = await sub.resume_code(owner)
        assert second != first
        kept = _kept(s)
        assert inner.resume_by_code(first) is None, "прежний код выхода после нового выпуска принят"
        assert inner.resume_by_code(second) is not None
    assert first not in kept and second not in kept, "код выхода лежит в таблице исходов или журнале"
